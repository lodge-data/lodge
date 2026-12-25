"""Fair turn order across tenants for every shared worker queue.

One broker queue, or one table of queued rows, serves every tenant. Taken in
arrival order, the tenant that queues the most work holds every worker slot
and everyone else waits behind its whole backlog. Turn order instead deals
waiting work round-robin: across tenants, then across one tenant's groups
(projects), then oldest first inside a group. The tenant (or group) holding
the fewest live slots goes first, then the one served least recently, so a
backlog alternates with every other waiting tenant instead of draining
before them.

Interactive work, which a person started and is waiting on, is dealt ahead
of background work (timers, sensors, sweeps), but only while its tenant holds
no more than an even share of the running slots among the tenants competing
for them. A tenant over its share has its interactive work dealt as
background, so scripting API calls cannot push other tenants' timers back:
it still alternates with them, and gets ahead again once it is back within
its share. Inside each class the dealing is the same.

This module only orders. Each queue decides what a turn means for it: the
materialization Job refuses and re-offers a delivered run that does not hold
the turn (``backend.modules.ontology.projection.fair_queue``), the broker
admission for connector and pipeline messages does the same per message
(``backend.workers.fair_admission``), and the asset-graph drain picks its
next rows in this order (``backend.modules.asset_graph.dispatch.fair_pick``).
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Hashable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Protocol, TypeVar

from backend.core.utils.datetime import to_aware_utc

INTERACTIVE = 0
BACKGROUND = 1

_EPOCH = datetime.min.replace(tzinfo=timezone.utc)

_T = TypeVar("_T", bound="FairCandidate")
_K = TypeVar("_K", bound=Hashable)


class FairCandidate(Protocol):
    """Anything that can wait for a turn: a run row, a broker message."""

    @property
    def id(self) -> Hashable: ...

    @property
    def tenant_id(self) -> uuid.UUID | None: ...

    @property
    def project_id(self) -> Hashable: ...

    @property
    def created_at(self) -> datetime | None: ...


@dataclass(frozen=True)
class Service:
    """How much of the worker a tenant or group holds, and when it last did."""

    live: int = 0
    last_claimed_at: datetime | None = None


def utc(value: datetime | None) -> datetime:
    return _EPOCH if value is None else to_aware_utc(value)


def _priority_of(candidate: FairCandidate) -> int:
    """``INTERACTIVE`` or ``BACKGROUND``; candidates without one are background."""

    return int(getattr(candidate, "priority", BACKGROUND))


def _live(service: Mapping[_K, Service], key: _K) -> int:
    held = service.get(key)
    return held.live if held is not None else 0


def _within_share(
    tenant_service: Mapping[uuid.UUID | None, Service],
    tenants: Iterable[uuid.UUID | None],
) -> frozenset[uuid.UUID | None]:
    """The tenants whose interactive work is still dealt as interactive.

    Competing tenants are ``tenants`` (those with work waiting) plus every
    tenant already running a slot. A tenant is within its share while it runs
    no more than the even split of all their running slots. With every slot
    free, or one tenant alone, every tenant is within its share.
    """

    competing = set(tenants) | {tenant for tenant, held in tenant_service.items() if held.live > 0}
    live = {tenant: _live(tenant_service, tenant) for tenant in competing}
    total = sum(live.values())
    return frozenset(tenant for tenant, count in live.items() if count * len(live) <= total)


def _effective_priority(candidate: FairCandidate, within: Collection[uuid.UUID | None]) -> int:
    """The class a candidate is dealt in: interactive only within its tenant's share."""

    priority = _priority_of(candidate)
    if priority == INTERACTIVE and candidate.tenant_id not in within:
        return BACKGROUND
    return priority


def _rank_of(candidate: FairCandidate) -> int:
    """Preference inside one group before age; lower goes first. Default 0."""

    return int(getattr(candidate, "rank", 0))


def _round_robin(sequences: Sequence[Sequence[_T]]) -> list[_T]:
    dealt: list[_T] = []
    for index in range(max((len(sequence) for sequence in sequences), default=0)):
        dealt.extend(sequence[index] for sequence in sequences if index < len(sequence))
    return dealt


def _deal(groups: Mapping[_K, list[_T]], service: Mapping[_K, Service]) -> list[_T]:
    """Round-robin over groups of candidates, the group owed a turn first.

    Fewest live slots first, then least recently claimed. Ties fall back to
    the longest wait, then to a stable key so two workers deciding at once
    agree.
    """

    def rank(item: tuple[_K, list[_T]]) -> tuple[int, datetime, datetime, str]:
        key, candidates = item
        held = service.get(key) or Service()
        oldest = min(utc(candidate.created_at) for candidate in candidates)
        return (held.live, utc(held.last_claimed_at), oldest, str(key))

    return _round_robin([candidates for _key, candidates in sorted(groups.items(), key=rank)])


def _fair_order_one_class(
    candidates: Iterable[_T],
    *,
    tenant_service: Mapping[uuid.UUID | None, Service],
    project_service: Mapping[Any, Service],
) -> list[_T]:
    by_tenant: dict[uuid.UUID | None, dict[Hashable, list[_T]]] = {}
    for candidate in candidates:
        by_tenant.setdefault(candidate.tenant_id, {}).setdefault(candidate.project_id, []).append(
            candidate
        )
    tenant_sequences: dict[uuid.UUID | None, list[_T]] = {}
    for tenant_id, projects in by_tenant.items():
        for project_candidates in projects.values():
            project_candidates.sort(
                key=lambda candidate: (
                    _rank_of(candidate),
                    utc(candidate.created_at),
                    str(candidate.id),
                )
            )
        tenant_sequences[tenant_id] = _deal(projects, project_service)
    return _deal(tenant_sequences, tenant_service)


def fair_order(
    candidates: Iterable[_T],
    *,
    tenant_service: Mapping[uuid.UUID | None, Service],
    project_service: Mapping[Any, Service] | None = None,
) -> list[_T]:
    """Every waiting candidate in the order the worker should take turns on them.

    Interactive candidates of tenants within their share come first, each
    class dealt round-robin on its own. ``project_service`` may be omitted
    when groups carry no service history.
    """

    pending = list(candidates)
    within = _within_share(tenant_service, {candidate.tenant_id for candidate in pending})
    by_priority: dict[int, list[_T]] = {}
    for candidate in pending:
        by_priority.setdefault(_effective_priority(candidate, within), []).append(candidate)
    ordered: list[_T] = []
    for priority in sorted(by_priority):
        ordered.extend(
            _fair_order_one_class(
                by_priority[priority],
                tenant_service=tenant_service,
                project_service=project_service or {},
            )
        )
    return ordered


def owed_ahead(
    holder: FairCandidate,
    current: FairCandidate,
    *,
    tenant_service: Mapping[uuid.UUID | None, Service],
    waiting_tenants: Iterable[uuid.UUID | None],
) -> bool:
    """Whether ``holder``, first in turn order, is owed its turn ahead of ``current``.

    Interactive work is owed it ahead of background work while its tenant is
    within its share (``waiting_tenants`` plus every running tenant compete,
    as in ``fair_order``); within a class, a tenant running fewer slots is.
    Ties keep the current work going, so two tenants holding equal shares
    never trade turns for nothing.
    """

    within = _within_share(tenant_service, waiting_tenants)
    holder_priority = _effective_priority(holder, within)
    current_priority = _effective_priority(current, within)
    if holder_priority != current_priority:
        return holder_priority < current_priority
    return _live(tenant_service, holder.tenant_id) < _live(tenant_service, current.tenant_id)


__all__ = [
    "BACKGROUND",
    "INTERACTIVE",
    "FairCandidate",
    "Service",
    "fair_order",
    "owed_ahead",
    "utc",
]
