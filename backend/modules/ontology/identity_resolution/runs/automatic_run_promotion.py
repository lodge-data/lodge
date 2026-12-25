"""Promote pending automatic resolution requests into queued runs.

``automatic_runs`` writes the requests; this module starts them. Promotion runs
in short transactions only, serialized per (project, branch, contract type) by
an advisory lock, from three places: right after a materialization's terminal
commit, after a resolution worker finishes a run, and in
``entity_resolution_recovery_1m`` for anything stranded by a crash. The first two
also ask ``linked_record_requests`` whether changed links left groups to merge.
"""

from __future__ import annotations

import logging
import uuid
from collections.abc import Callable
from contextlib import AbstractContextManager
from typing import Any

from sqlalchemy import func, text
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import current_project_branch_id, selected_branch_scope
from backend.models.base import utcnow
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_CANCELLED,
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_PENDING,
    RESOLUTION_RUN_QUEUED,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_constants import (
    TERMINAL_RESOLUTION_RUN_STATUSES,
    is_active_root_conflict,
)
from backend.modules.ontology.asset_contracts.types import ENTITY_RESOLUTION_CONTRACT_WILDCARD
from backend.modules.ontology.identity_resolution.candidates.model_asset_encoder import (
    MODEL_REQUESTER_KEY,
    uses_model_asset,
)
from backend.modules.ontology.identity_resolution.contract_admin import active_contract_for_type
from backend.modules.ontology.identity_resolution.runs.automatic_runs import (
    GRAPH_REPAIR_ENGINE,
    SKIP_CONTRACT_CANNOT_RUN,
    SKIP_NO_ACTIVE_CONTRACT,
    active_root_run,
    pending_runs_query,
    runs_automatically,
)
from backend.modules.ontology.identity_resolution.runs.linked_record_requests import (
    request_linked_record_runs,
)
from backend.modules.ontology.identity_resolution.runs.progress import (
    cancelled_progress_payload,
)
from backend.modules.ontology.identity_resolution.runs.run_events import (
    publish_resolution_run_terminal_event,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    REQUESTED_METADATA_KEY,
    contract_run_metadata,
)
from backend.modules.ontology.identity_resolution.runs.runs import validated_resolution_contract
from backend.modules.ontology.identity_resolution.types import InvalidResolutionContractError

logger = logging.getLogger(__name__)

_PROMOTION_SCAN_LIMIT = 100

SessionFactory = Callable[[], AbstractContextManager[Session]]


def promote_pending_resolution_run(
    session: Session,
    *,
    project_id: uuid.UUID,
    entity_type_name: str,
) -> uuid.UUID | None:
    """Queue the type's pending run when nothing else of that type is active.

    Commits. Returns the id of the run it queued, which the caller enqueues.
    """

    _lock_type_slot(session, project_id=project_id, entity_type_name=entity_type_name)
    pending = list(
        session.exec(
            pending_runs_query(
                project_id=project_id, entity_type_name=entity_type_name
            ).with_for_update(skip_locked=True)
        ).all()
    )
    if not pending:
        session.commit()
        return None
    keep, duplicates = pending[0], pending[1:]
    for duplicate in duplicates:
        close_pending_request(
            session,
            duplicate,
            status=RESOLUTION_RUN_CANCELLED,
            detail={"reason": "coalesced", "coalesced_into_run_id": str(keep.id)},
        )
    if (
        active_root_run(session, project_id=project_id, entity_type_name=entity_type_name)
        is not None
    ):
        session.commit()
        return None
    contract = active_contract_for_type(
        session, tenant_id=keep.tenant_id, project_id=project_id, entity_type_name=entity_type_name
    )
    if contract is None or not runs_automatically(contract):
        close_pending_request(
            session,
            keep,
            status=RESOLUTION_RUN_CANCELLED,
            detail={"reason": SKIP_NO_ACTIVE_CONTRACT},
        )
        session.commit()
        return None
    try:
        contract, engine = validated_resolution_contract(
            session, tenant_id=keep.tenant_id, project_id=project_id, contract_id=contract.id
        )
        model_authority = None
        if uses_model_asset(contract.splink_blocking_config or {}):
            from backend.modules.ontology.identity_resolution.model_delegation import (
                read_contract_model_delegation,
            )

            model_authority = read_contract_model_delegation(contract)
            if model_authority is None:
                raise InvalidResolutionContractError(
                    "Authorize this resolution setup from a signed-in session before retrying."
                )
    except InvalidResolutionContractError as exc:
        keep.contract_id = contract.id
        keep.contract_version = contract.version
        close_pending_request(
            session,
            keep,
            status=RESOLUTION_RUN_FAILED,
            detail={"reason": SKIP_CONTRACT_CANNOT_RUN},
            error_text=str(exc),
        )
        session.commit()
        return None
    try:
        with session.begin_nested():
            _queue(keep, contract=contract, engine=engine, model_authority=model_authority)
            session.flush()
    except IntegrityError as exc:
        # A run started through the API between the active-root read and this
        # flush. The request keeps waiting behind it.
        if not is_active_root_conflict(exc):
            raise
        session.commit()
        return None
    session.commit()
    return keep.id


def promote_stranded_pending_runs(session: Session) -> list[uuid.UUID]:
    """Promote every pending run in the ambient branch scope that can start."""

    keys = session.exec(
        select(col(EntityResolutionRun.project_id), col(EntityResolutionRun.entity_type_name))
        .where(col(EntityResolutionRun.status) == RESOLUTION_RUN_PENDING)
        .group_by(col(EntityResolutionRun.project_id), col(EntityResolutionRun.entity_type_name))
        .order_by(func.min(EntityResolutionRun.created_at))
        .limit(_PROMOTION_SCAN_LIMIT)
    ).all()
    session.commit()
    promoted: list[uuid.UUID] = []
    for project_id, entity_type_name in keys:
        run_id = promote_pending_resolution_run(
            session, project_id=project_id, entity_type_name=entity_type_name
        )
        if run_id is not None:
            promoted.append(run_id)
    return promoted


def promote_after_materialization(
    get_session: SessionFactory,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
    entity_type_name: str | None,
) -> None:
    """Start the request a materialization just committed, without waiting a sweep tick.

    The request is keyed by its governing contract's type: the mapping's type
    or the wildcard. Each key costs one short transaction when nothing waits.
    The refresh may also have changed which records other entities link to.
    """

    promoted: list[uuid.UUID] = []
    try:
        with tenant_scope(tenant_id), selected_branch_scope(project_branch_id):
            with get_session() as session:
                for run_type in (
                    (entity_type_name, ENTITY_RESOLUTION_CONTRACT_WILDCARD)
                    if entity_type_name
                    else ()
                ):
                    run_id = promote_pending_resolution_run(
                        session, project_id=project_id, entity_type_name=run_type
                    )
                    if run_id is not None:
                        promoted.append(run_id)
    except Exception:
        # The materialization is already terminal and its request is durable;
        # entity_resolution_recovery_1m promotes it on its next tick.
        logger.exception(
            "promoting the resolution request for %s in project %s failed; "
            "the recovery sweep will promote it",
            entity_type_name,
            project_id,
        )
    for run_id in promoted:
        dispatch_resolution_run(run_id, project_branch_id=project_branch_id)
    _start_linked_record_runs(
        get_session,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=project_branch_id,
    )


def _start_linked_record_runs(
    get_session: SessionFactory,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> None:
    """Request, queue and dispatch the runs that changed links made necessary."""

    promoted: list[uuid.UUID] = []
    try:
        with (
            tenant_scope(tenant_id),
            selected_branch_scope(project_branch_id),
            get_session() as session,
        ):
            requested = request_linked_record_runs(
                session, tenant_id=tenant_id, project_id=project_id
            )
            for run_type in requested:
                run_id = promote_pending_resolution_run(
                    session, project_id=project_id, entity_type_name=run_type
                )
                if run_id is not None:
                    promoted.append(run_id)
    except Exception:
        # Nothing is lost: the next refresh or finished run of the project
        # reads the same waiting groups from the graph.
        logger.exception(
            "checking linked records of project %s for resolution failed; "
            "the next refresh or resolution run checks again",
            project_id,
        )
    for run_id in promoted:
        dispatch_resolution_run(run_id, project_branch_id=project_branch_id)


def promote_after_resolution_run(
    get_session: SessionFactory,
    *,
    run_id: uuid.UUID,
    project_branch_id: uuid.UUID | None,
) -> None:
    """Start the follow-up queued behind a run that just finished.

    The records it merged may be what entities of another type link to, so
    those types are checked too.
    """

    try:
        with selected_branch_scope(project_branch_id), get_session() as session:
            finished = session.exec(
                select(EntityResolutionRun).where(col(EntityResolutionRun.id) == run_id)
            ).one_or_none()
            if (
                finished is None
                or finished.status not in TERMINAL_RESOLUTION_RUN_STATUSES
                or finished.engine == GRAPH_REPAIR_ENGINE
                or (finished.metadata_json or {}).get("resolution_cycle", {}).get("cycle_run_id")
            ):
                # Repair jobs and convergence passes never hold the type's slot.
                return
            tenant_id, project_id = finished.tenant_id, finished.project_id
            with tenant_scope(tenant_id):
                follow_up = promote_pending_resolution_run(
                    session,
                    project_id=project_id,
                    entity_type_name=finished.entity_type_name,
                )
    except Exception:
        logger.exception(
            "promoting the follow-up of resolution run %s failed; "
            "the recovery sweep will promote it",
            run_id,
        )
        return
    if follow_up is not None:
        dispatch_resolution_run(follow_up, project_branch_id=project_branch_id)
    _start_linked_record_runs(
        get_session,
        tenant_id=tenant_id,
        project_id=project_id,
        project_branch_id=project_branch_id,
    )


def dispatch_resolution_run(run_id: uuid.UUID, *, project_branch_id: uuid.UUID | None) -> None:
    """Offer a committed queued run to the resolution worker.

    A failed send leaves a queued run with no lease, which
    ``entity_resolution_recovery_1m`` reserves and re-sends.
    """

    from backend.workers.entity_resolution import enqueue_entity_resolution_run

    try:
        enqueue_entity_resolution_run(run_id=run_id, project_branch_id=project_branch_id)
    except Exception:
        logger.exception(
            "resolution run %s broker offer failed; the recovery sweep will re-send it", run_id
        )


def _lock_type_slot(session: Session, *, project_id: uuid.UUID, entity_type_name: str) -> None:
    """Serialize promotions of one (project, branch, type) for this transaction."""

    branch_id = current_project_branch_id()
    key = f"entity_resolution_promotion:{project_id}:{branch_id or 'main'}:{entity_type_name}"
    session.execute(text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"), {"key": key})


def _queue(
    run: EntityResolutionRun,
    *,
    contract: EntityResolutionContract,
    engine: str,
    model_authority: dict | None,
) -> None:
    run.status = RESOLUTION_RUN_QUEUED
    run.contract_id = contract.id
    run.contract_version = contract.version
    run.engine = engine
    metadata = {**dict(run.metadata_json or {}), **contract_run_metadata(contract, engine)}
    metadata.pop(MODEL_REQUESTER_KEY, None)
    if model_authority is not None:
        metadata[MODEL_REQUESTER_KEY] = model_authority
    run.metadata_json = metadata
    run.progress = {"stage": "queued", "detail": {}, "updated_at": utcnow().isoformat()}
    run.updated_at = utcnow()


def close_pending_request(
    session: Session,
    run: EntityResolutionRun,
    *,
    status: str,
    detail: dict[str, Any],
    error_text: str | None = None,
) -> None:
    """End a request that never started, recording why under ``closed_before_start``."""

    now = utcnow()
    run.status = status
    run.completed_at = now
    run.updated_at = now
    run.error_text = error_text
    if status == RESOLUTION_RUN_CANCELLED:
        run.progress = {**cancelled_progress_payload(), "detail": detail}
    else:
        run.progress = {"stage": status, "detail": detail, "updated_at": now.isoformat()}
    requested = dict((run.metadata_json or {}).get(REQUESTED_METADATA_KEY) or {})
    run.metadata_json = {
        **dict(run.metadata_json or {}),
        REQUESTED_METADATA_KEY: {**requested, "closed_before_start": detail},
    }
    session.add(run)
    session.flush()
    publish_resolution_run_terminal_event(session, run=run)


__all__ = [
    "close_pending_request",
    "dispatch_resolution_run",
    "promote_after_materialization",
    "promote_after_resolution_run",
    "promote_pending_resolution_run",
    "promote_stranded_pending_runs",
]
