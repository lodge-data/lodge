"""Pass freed admission straight to the runs refused for it.

Admission refuses a run while another materialization of the same project
holds the project's slot, while its tenant holds its whole share of the
worker Job, or while a mapping purge of its tenant runs or waits; the refused
delivery is consumed. Left alone, the run waits for its dispatch reservation
to expire and the recovery sweep to resend it, which then pays a cold Job
start: a six-second materialization queued behind another one showed minutes
of ``queued``. The worker that frees admission is warm and knows the moment
it frees, so it re-offers the waiters.
"""

from __future__ import annotations

import logging
import uuid
from typing import Any, Callable

from backend.core.runtime import RunKind
from backend.core.runtime.dispatch import renew_dispatch
from backend.modules.ontology.projection.materialization_run_kind import (
    MATERIALIZATION_RUN_KIND,
    offer_materialization_run,
)
from backend.modules.ontology.tabular_mapping.project_slots import small_lane_enabled
from backend.modules.ontology.tabular_mapping.purge_admission import (
    BLOCKED_BEHIND_MATERIALIZATION,
    PURGE_WAITING_REASONS,
    oldest_purge_waiter,
    purge_tenant,
)
from backend.modules.ontology.tabular_mapping.purge_run_kind import (
    MAPPING_PURGE_RUN_KIND,
    dispatch_mapping_purge_run,
)
from backend.modules.ontology.tabular_mapping.writer_admission import (
    lock_admission,
    oldest_admission_waiter,
    oldest_tenant_admission_waiter,
    purge_yielding_waiters,
    tenant_admission_cap,
)

logger = logging.getLogger(__name__)

#: A run that waits for freed admission: its id and branch scope.
_Waiter = tuple[uuid.UUID, uuid.UUID | None]
_Offer = Callable[..., None]


def offer_next_admission_waiter(
    session_factory: Callable[[], Any],
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> list[uuid.UUID]:
    """Hand the admission a finished materialization freed to the runs waiting for it.

    Called after the run's terminal commit. A purge of the tenant waiting for
    its materializations goes first: while it waits, the tenant's
    materializations yield to it, so offering them would only be refused.
    Otherwise one run is offered per freed slot, the oldest waiter of
    ``project_id`` that can start and, under a tenant cap, of ``tenant_id``.
    The claim path still decides fair turns and admission, so a waiter that is
    still blocked is refused again and the next finishing run offers again.
    Each renewed reservation commits before its send, so recovery does not
    send a second offer. A failure is logged and left to recovery, never raised: the run
    that called this has already finished. Returns the runs offered.
    """

    purge = _renew_one(
        session_factory,
        f"purge of tenant {tenant_id}",
        MAPPING_PURGE_RUN_KIND,
        lambda session: _locked(
            session,
            exclusive=False,
            find=lambda: oldest_purge_waiter(
                session, tenant_id=tenant_id, reasons=(BLOCKED_BEHIND_MATERIALIZATION,)
            ),
        ),
    )
    if purge is not None:
        return _offer([purge], dispatch_mapping_purge_run)

    finders: list[tuple[str, Callable[[Any], Any]]] = [
        (f"project {project_id}", lambda session: oldest_admission_waiter(session, project_id))
    ]
    if small_lane_enabled():
        # The finished run may have held a small lane, which only a small
        # waiter can take; the waiter above may be a large one.
        finders.append(
            (
                f"project {project_id} small lane",
                lambda session: oldest_admission_waiter(session, project_id, small_only=True),
            )
        )
    if tenant_admission_cap():
        finders.append(
            (
                f"tenant {tenant_id}",
                lambda session: oldest_tenant_admission_waiter(session, tenant_id),
            )
        )
    waiters: list[_Waiter] = []
    for scope, find in finders:
        waiter = _renew_one(session_factory, scope, MATERIALIZATION_RUN_KIND, find)
        if waiter is not None and waiter not in waiters:
            waiters.append(waiter)
    return _offer(waiters, offer_materialization_run)


def offer_after_purge(
    session_factory: Callable[[], Any], *, purge_run_id: uuid.UUID
) -> list[uuid.UUID]:
    """Hand the admission a finished purge freed to the runs waiting for it.

    Called after the purge's terminal commit, whatever its outcome. Another
    purge of the tenant goes first; otherwise the oldest yielding
    materialization of each of the tenant's projects is offered. Returns the
    runs offered and never raises.
    """

    try:
        with session_factory() as session:
            tenant_id = purge_tenant(session, purge_run_id)
            session.commit()
    except Exception:  # noqa: BLE001 - recovery re-offers on expiry
        logger.exception("purge admission handoff could not read purge %s", purge_run_id)
        return []

    purge = _renew_one(
        session_factory,
        f"purge of tenant {tenant_id}",
        MAPPING_PURGE_RUN_KIND,
        lambda session: _locked(
            session,
            exclusive=True,
            find=lambda: oldest_purge_waiter(
                session, tenant_id=tenant_id, reasons=PURGE_WAITING_REASONS, exclude=purge_run_id
            ),
        ),
    )
    if purge is not None:
        return _offer([purge], dispatch_mapping_purge_run)
    return _offer(_renew_yielding(session_factory, tenant_id), offer_materialization_run)


def _locked(session: Any, *, exclusive: bool, find: Callable[[], Any]) -> Any:
    # Refusals happen under the admission lock: holding it here means a
    # refusal racing this read has committed and is seen.
    lock_admission(session, shared=not exclusive)
    return find()


def _renew_one(
    session_factory: Callable[[], Any],
    scope: str,
    kind: RunKind,
    find: Callable[[Any], Any],
) -> _Waiter | None:
    try:
        with session_factory() as session:
            waiter = find(session)
            if waiter is None:
                session.commit()
                return None
            found: _Waiter = (waiter.id, waiter.project_branch_id)
            renewed = renew_dispatch(session, kind, found[0])
            session.commit()
    except Exception:  # noqa: BLE001 - recovery re-offers on expiry
        logger.exception("admission handoff failed for %s", scope)
        return None
    return found if renewed else None


def _renew_yielding(
    session_factory: Callable[[], Any], tenant_id: uuid.UUID | None
) -> list[_Waiter]:
    try:
        with session_factory() as session:
            lock_admission(session, shared=False)
            renewed = [
                (run.id, run.project_branch_id)
                for run in purge_yielding_waiters(session, tenant_id)
                if renew_dispatch(session, MATERIALIZATION_RUN_KIND, run.id)
            ]
            session.commit()
    except Exception:  # noqa: BLE001 - recovery re-offers on expiry
        logger.exception("purge admission handoff failed for tenant %s", tenant_id)
        return []
    return renewed


def _offer(waiters: list[_Waiter], offer: _Offer) -> list[uuid.UUID]:
    offered: list[uuid.UUID] = []
    for run_id, branch_id in waiters:
        try:
            offer(run_id=run_id, project_branch_id=branch_id)
        except Exception:  # noqa: BLE001 - the renewed reservation expires into recovery
            logger.exception("admission handoff could not offer run %s", run_id)
            continue
        logger.info("admission handed to run %s", run_id)
        offered.append(run_id)
    return offered


__all__ = ["offer_after_purge", "offer_next_admission_waiter"]
