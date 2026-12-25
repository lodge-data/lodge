"""Admit an HTTP request without serialising its tenant.

The path every authenticated request takes, in order:

1. the scope's policy, tenant status and billing write block, from a
   per-process cache refreshed
   every ``POLICY_TTL_S`` (a suspended tenant is refused within that time, and
   a policy edit applies within it; a database failure serves the cached entry
   for up to ``POLICY_STALE_OK_S`` rather than failing requests);
2. the in-flight ceiling, one atomic Redis operation (``request_concurrency``);
3. allowances, from a snapshot plus this process's unflushed usage
   (``request_usage``); exact, locked admission only inside an allowance's margin;
4. the request is counted in memory and flushed in aggregate.

No step takes a database lock or issues a statement on a request in steady state.
Worker job and connection admission do not use this module.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field

from backend.config import settings
from backend.modules.metering.admission import AdmissionRefused
from backend.modules.metering.policy import ResourcePolicy
from backend.modules.metering.request_concurrency import RENEW_INTERVAL_S, ConcurrencyLeases, Lease
from backend.modules.metering.request_usage import (
    FLUSH_INTERVAL_S,
    FLUSH_THRESHOLD,
    AllowanceGuard,
    SessionFactory,
    UsageBuffer,
    write_buckets,
)
from backend.modules.metering.resources import policy_from_settings, policy_state
from backend.modules.metering.write_gate import write_block

logger = logging.getLogger(__name__)

POLICY_TTL_S = 2.0
POLICY_STALE_OK_S = 30.0
_POLICY_FORGET_S = 600.0
_LOG_EVERY_S = 30.0

Reservation = tuple[uuid.UUID, str, uuid.UUID | None]

#: The in-flight scopes one request takes a slot from, given its tenant's policy
#: (``None`` when the tenant has none), as ``(scope, limit)`` pairs. A pair with
#: no limit takes no slot. Without lanes a request takes one slot of its
#: tenant's ``max_concurrent_requests``; an API key or a public app names its
#: own lane instead, so it cannot drain the slots the tenant's people need.
ConcurrencyLanes = Callable[[ResourcePolicy | None], Sequence[tuple[str, int | None]]]


@dataclass
class _PolicyEntry:
    policy: ResourcePolicy | None
    active: bool
    missing: bool
    loaded: float
    #: Why the tenant may only read (``billing_restricted``, ``spend_cap_reached``).
    write_block: str | None = None


@dataclass
class Admitted:
    """What one scope admitted: its concurrency slots, and where its usage is recorded."""

    tenant_id: uuid.UUID | None
    leases: list[Lease] = field(default_factory=list)
    # Set when the exact path reserved rows; the middleware settles those.
    reservations: list[Reservation] = field(default_factory=list)
    counted_in_memory: bool = False


class RequestAdmission:
    def __init__(self) -> None:
        self._initialise()

    def _initialise(self) -> None:
        self.usage = UsageBuffer()
        self.leases = ConcurrencyLeases()
        self.guard = AllowanceGuard(time.monotonic)
        self._policies: dict[uuid.UUID, _PolicyEntry] = {}
        self._deployment_memo: tuple[object, ResourcePolicy | None] | None = None
        self._factory: SessionFactory | None = None
        self._task: asyncio.Task | None = None
        self._task_loop: asyncio.AbstractEventLoop | None = None
        self._wake: asyncio.Event | None = None
        self._last_logged = 0.0

    def reset(self) -> None:
        """Forget all in-process state. Tests start each case from nothing."""
        if self._task is not None and not self._task.done():
            try:
                self._task.cancel()
            except RuntimeError:
                pass
        self._initialise()

    # -- policy -----------------------------------------------------------

    def _deployment_policy(self) -> ResourcePolicy | None:
        raw = settings.deployment_resource_limits
        memo = self._deployment_memo
        if memo is None or memo[0] != raw:
            memo = self._deployment_memo = (
                copy.deepcopy(raw),
                policy_from_settings(raw),
            )
        return memo[1]

    def _load_policy(self, tenant_id: uuid.UUID, factory: SessionFactory) -> _PolicyEntry:
        with factory() as session:
            try:
                policy, active = policy_state(session, tenant_id)
            except AdmissionRefused:
                return _PolicyEntry(None, False, True, time.monotonic())
            block = write_block(session, tenant_id)
        return _PolicyEntry(policy, active, False, time.monotonic(), block)

    async def policy(
        self, tenant_id: uuid.UUID | None, factory: SessionFactory
    ) -> tuple[ResourcePolicy | None, bool]:
        if tenant_id is None:
            return self._deployment_policy(), True
        entry = await self._entry(tenant_id, factory)
        return entry.policy, entry.active

    async def _entry(self, tenant_id: uuid.UUID, factory: SessionFactory) -> _PolicyEntry:
        entry = self._policies.get(tenant_id)
        now = time.monotonic()
        if entry is None or now - entry.loaded >= POLICY_TTL_S:
            try:
                entry = await asyncio.to_thread(self._load_policy, tenant_id, factory)
            except Exception:
                if entry is None or now - entry.loaded >= POLICY_STALE_OK_S:
                    raise
                logger.warning("Policy refresh failed; serving the cached policy", exc_info=True)
            else:
                self._policies[tenant_id] = entry
        if entry.missing:
            raise AdmissionRefused("api_calls", "tenant_unavailable")
        return entry

    # -- admission --------------------------------------------------------

    async def admit(
        self,
        tenant_id: uuid.UUID | None,
        *,
        enforce: bool,
        factory: SessionFactory,
        reserve_exact: Callable[[], list[Reservation]],
        lanes: ConcurrencyLanes | None = None,
        writes: bool = False,
    ) -> Admitted | None:
        """Admit one request for ``tenant_id`` (``None`` is the deployment).

        ``reserve_exact`` runs the locked reservation in a thread; it is used
        only when an allowance is inside its margin. ``lanes`` replaces the
        tenant's in-flight ceiling with the request's own scopes; the tenant's
        allowances are counted either way. ``writes`` marks a request a
        read-only tenant may not make (see ``write_block``).
        """
        self._factory = factory
        self._ensure_maintenance()
        if tenant_id is None:
            policy, active = self._deployment_policy(), True
        else:
            entry = await self._entry(tenant_id, factory)
            policy, active = entry.policy, entry.active
            if writes and entry.write_block is not None:
                raise AdmissionRefused("api_calls", entry.write_block)
        scopes = _concurrency_scopes(tenant_id, policy, lanes)
        if policy is None and not scopes:
            return None
        admitted = Admitted(tenant_id)
        if not enforce:
            if policy is not None:
                self._count(admitted)
            return admitted
        if policy is not None and not active:
            raise AdmissionRefused("api_calls", "tenant_unavailable")
        try:
            await self._take_slots(admitted, scopes)
            if policy is not None:
                await self._admit_allowances(admitted, policy, factory, reserve_exact)
        except BaseException:
            await asyncio.shield(self.finish([admitted], 0))
            raise
        return admitted

    async def _take_slots(self, admitted: Admitted, scopes: Sequence[tuple[str, int]]) -> None:
        for scope, limit in scopes:
            admitted.leases.append(await self.leases.acquire(scope, limit))

    async def hold(self, scopes: Sequence[tuple[str, int]]) -> Admitted:
        """Take one slot of each scope, with no tenant to count usage against."""
        # Renewal keeps a long response's slots held past the lease TTL.
        self._ensure_maintenance()
        admitted = Admitted(None)
        try:
            await self._take_slots(admitted, scopes)
        except BaseException:
            await asyncio.shield(self.finish([admitted], 0))
            raise
        return admitted

    async def _admit_allowances(
        self,
        admitted: Admitted,
        policy: ResourcePolicy,
        factory: SessionFactory,
        reserve_exact: Callable[[], list[Reservation]],
    ) -> None:
        """Count the request against its tenant's allowances, exactly near a limit."""
        if await self.guard.check(admitted.tenant_id, policy, self.usage, factory):
            await self.flush()
            admitted.reservations = await asyncio.to_thread(reserve_exact)
        else:
            self._count(admitted)

    def _count(self, admitted: Admitted) -> None:
        admitted.counted_in_memory = True
        self.usage.add(admitted.tenant_id, "api_calls", 1)
        if self.usage.waiting() >= FLUSH_THRESHOLD and self._wake is not None:
            self._wake.set()

    async def finish(self, admitted: list[Admitted], sent_bytes: int) -> None:
        """Release slots and record what a finished request sent."""
        for item in admitted:
            if item.counted_in_memory:
                self.usage.add(item.tenant_id, "egress_bytes", sent_bytes)
            leases, item.leases = item.leases, []
            for lease in leases:
                await self.leases.release(lease)

    # -- recording --------------------------------------------------------

    async def flush(self) -> None:
        """Write everything counted so far; a failure keeps it for the next flush."""
        factory = self._factory
        taken = self.usage.take_dirty()
        if not taken or factory is None:
            return

        def write() -> None:
            with factory() as session:
                write_buckets(session, self.usage.process_id, taken)
                session.commit()

        try:
            await asyncio.to_thread(write)
        except BaseException as exc:
            self.usage.restore(taken)
            if isinstance(exc, Exception):
                self._log_throttled("Request usage flush failed; it will be retried")
            raise

    def _log_throttled(self, message: str) -> None:
        now = time.monotonic()
        if now - self._last_logged >= _LOG_EVERY_S:
            self._last_logged = now
            logger.warning(message, exc_info=True)

    async def shutdown(self) -> None:
        """Flush on graceful stop and end the maintenance task."""
        task, self._task = self._task, None
        if task is not None and not task.done():
            task.cancel()
        try:
            await self.flush()
        except Exception:
            logger.exception("Request usage could not be flushed at shutdown")

    # -- maintenance ------------------------------------------------------

    def _ensure_maintenance(self) -> None:
        loop = asyncio.get_running_loop()
        if self._task is None or self._task.done() or self._task_loop is not loop:
            self._wake = asyncio.Event()
            self._task_loop = loop
            self._task = loop.create_task(self._maintain(self._wake))

    async def _maintain(self, wake: asyncio.Event) -> None:
        next_renew = time.monotonic() + RENEW_INTERVAL_S
        while True:
            try:
                await asyncio.wait_for(wake.wait(), FLUSH_INTERVAL_S)
            except asyncio.TimeoutError:
                pass
            wake.clear()
            try:
                await self.flush()
                await asyncio.to_thread(self._refresh_overrides)
                due = self.guard.refresh_due()
                if due and self._factory is not None:
                    await asyncio.to_thread(self.guard.reload, self._factory, due)
                if time.monotonic() >= next_renew:
                    next_renew = time.monotonic() + RENEW_INTERVAL_S
                    await self.leases.renew()
                self.usage.evict_closed()
                self._forget_idle_policies()
            except asyncio.CancelledError:
                raise
            except Exception:
                self._log_throttled("Request admission maintenance failed")

    def _refresh_overrides(self) -> None:
        """Pick up persisted deployment settings (rate-limited by the store)."""
        from backend.core.settings.store import refresh_overrides_if_stale

        if self._factory is not None:
            with self._factory() as session:
                refresh_overrides_if_stale(session)

    def _forget_idle_policies(self) -> None:
        now = time.monotonic()
        for tenant_id in [
            t for t, e in self._policies.items() if now - e.loaded > _POLICY_FORGET_S
        ]:
            del self._policies[tenant_id]


def _concurrency_scopes(
    tenant_id: uuid.UUID | None,
    policy: ResourcePolicy | None,
    lanes: ConcurrencyLanes | None,
) -> list[tuple[str, int]]:
    """The scopes this request takes a slot from, each with its ceiling."""
    if lanes is not None:
        return [(scope, limit) for scope, limit in lanes(policy) if limit is not None]
    if policy is None or policy.max_concurrent_requests is None:
        return []
    return [(str(tenant_id or "deployment"), policy.max_concurrent_requests)]


admission = RequestAdmission()
