"""Resolution runs requested because the policy changed, not the data.

A run is otherwise requested only when a source refresh writes entities of
the type (``automatic_runs``). A type whose sources are quiet would then keep
the verdicts an earlier policy reached forever, however that policy has since
been corrected. Two corrections matter:

* A new contract version. The type's latest run executed an older one.
* A new binary Fellegi-Sunter revision. The type's latest run recorded an
  older revision (or none, from before runs recorded it), and live pairs that
  an older revision rejected remain. Those are the verdicts a run with M3 or
  the LLM judge re-examines (``stale_fs_rejection_lane``). Deterministic
  contracts never consult FS, so a revision change alone never runs them.

Both are read from state rather than signalled by the writer, so a contract
edit never depends on queuing a run, and a sweep tick missed by a crash is
caught up by the next. Every run records its contract and revision when it is
created, whatever its outcome, so each change requests at most one run: a run
that fails under the new policy is not retried by this sweep. A request whose
contract cannot start is closed the way promotion closes one, as a failed run
with the reason, for the same effect. A type with no earlier root run is never
started here. Its first run comes from its first refresh, as before.

One query reads every type's latest root run, so a tick where nothing changed
costs two statements. The request goes through ``request_automatic_run``, so it
coalesces with any run a refresh requested and is promoted like one.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import tuple_
from sqlmodel import Session, col, select

from backend.core.middleware.tenant_context import tenant_scope
from backend.core.ontology.branch_scope import exact_branch_scope_clause
from backend.models.knowledge.identity_resolution import (
    RESOLUTION_RUN_FAILED,
    RESOLUTION_RUN_PENDING,
    RESOLUTION_STRATEGY_PROBABILISTIC_AUTO,
    EntityResolutionContract,
    EntityResolutionRun,
)
from backend.models.knowledge.identity_resolution_constants import (
    ACTIVE_RESOLUTION_RUN_STATUSES,
)
from backend.modules.ontology.identity_resolution.candidates.stale_fs_rejection_lane import (
    live_stale_fs_rejections_exist,
)
from backend.modules.ontology.identity_resolution.common import _active_entity_count_for_scope
from backend.modules.ontology.identity_resolution.decisions.stale_fs_rejections import (
    fs_revision_run_metadata,
)
from backend.modules.ontology.identity_resolution.runs.automatic_run_promotion import (
    close_pending_request,
)
from backend.modules.ontology.identity_resolution.runs.automatic_runs import (
    AUTOMATIC_STRATEGIES,
    SKIP_CONTRACT_CANNOT_RUN,
    request_automatic_run,
    resolves_operational_type,
    root_run_clauses,
)
from backend.modules.ontology.identity_resolution.runs.run_requests import (
    REQUESTED_METADATA_KEY,
)
from backend.modules.ontology.identity_resolution.type_scope import (
    candidate_type_scope,
    single_type_scope,
)

logger = logging.getLogger(__name__)

POLICY_CHANGE_TRIGGER = "policy_change"
CONTRACT_CHANGED = "contract_changed"
FS_REVISION_CHANGED = "fs_revision_changed"

TypeKey = tuple[uuid.UUID, str]


def request_runs_for_policy_changes(session: Session) -> list[uuid.UUID]:
    """Request a run for every type in the ambient branch scope whose policy changed.

    Returns the ids of the pending runs it wrote; the caller promotes them.
    """

    contracts = list(
        session.exec(
            select(EntityResolutionContract)
            .where(col(EntityResolutionContract.enabled).is_(True))
            .where(col(EntityResolutionContract.strategy).in_(AUTOMATIC_STRATEGIES))
            .where(col(EntityResolutionContract.project_id).is_not(None))
            .where(exact_branch_scope_clause(EntityResolutionContract))
        ).all()
    )
    latest_runs = _latest_root_runs(
        session,
        type_keys={
            (contract.project_id, contract.entity_type_name)
            for contract in contracts
            if contract.project_id is not None
        },
    )
    session.commit()
    requested: list[uuid.UUID] = []
    for contract in contracts:
        project_id = contract.project_id
        latest = latest_runs.get((project_id, contract.entity_type_name)) if project_id else None
        if project_id is None or latest is None or not _may_have_changed(contract, latest):
            continue
        # Read before the call: a rollback below expires the instance.
        label = (contract.id, contract.entity_type_name, project_id)
        try:
            with tenant_scope(contract.tenant_id):
                run_id = _request_if_policy_changed(
                    session, contract=contract, project_id=project_id, latest=latest
                )
            session.commit()
        except Exception:
            # One contract must not stall the recovery tick that follows.
            session.rollback()
            logger.exception(
                "checking resolution contract %s (%s, project %s) for a policy change failed",
                *label,
            )
            continue
        if run_id is not None:
            requested.append(run_id)
    return requested


def _latest_root_runs(
    session: Session, *, type_keys: set[TypeKey]
) -> dict[TypeKey, EntityResolutionRun]:
    """Each type's most recent root run, in any status.

    Runs closed before they started count: they record the contract and FS
    revision they were requested under, so a request that could not start is
    not repeated every tick.
    """

    if not type_keys:
        return {}
    project_id = col(EntityResolutionRun.project_id)
    entity_type_name = col(EntityResolutionRun.entity_type_name)
    runs = session.exec(
        select(EntityResolutionRun)
        .where(tuple_(project_id, entity_type_name).in_(sorted(type_keys)))
        .where(*root_run_clauses())
        .where(
            col(EntityResolutionRun.metadata_json)["requested"]["target_project_id"].astext.is_(
                None
            )
        )
        .where(exact_branch_scope_clause(EntityResolutionRun))
        .distinct(project_id, entity_type_name)
        .order_by(
            project_id,
            entity_type_name,
            col(EntityResolutionRun.created_at).desc(),
            col(EntityResolutionRun.id).desc(),
        )
    ).all()
    return {(run.project_id, run.entity_type_name): run for run in runs}


def _may_have_changed(contract: EntityResolutionContract, latest: EntityResolutionRun) -> bool:
    """The checks that need no query. A type whose latest run is active or
    pending is left alone: that run, or the one queued behind it, executes the
    current policy."""

    if latest.status in ACTIVE_RESOLUTION_RUN_STATUSES:
        return False
    return latest.contract_id != contract.id or _ran_under_older_fs_revision(contract, latest)


def _ran_under_older_fs_revision(
    contract: EntityResolutionContract, latest: EntityResolutionRun
) -> bool:
    if contract.strategy != RESOLUTION_STRATEGY_PROBABILISTIC_AUTO:
        return False
    recorded = latest.metadata_json or {}
    return any(recorded.get(key) != value for key, value in fs_revision_run_metadata().items())


def _request_if_policy_changed(
    session: Session,
    *,
    contract: EntityResolutionContract,
    project_id: uuid.UUID,
    latest: EntityResolutionRun,
) -> uuid.UUID | None:
    reasons = _policy_changes(session, contract=contract, project_id=project_id, latest=latest)
    if not reasons:
        return None
    # A contract change is the editor's request; a revision change only
    # repeats the type's last run under the code now deployed.
    actor_id = (
        contract.updated_by or contract.created_by
        if CONTRACT_CHANGED in reasons
        else latest.created_by
    )
    trigger: dict[str, object] = {
        "kind": POLICY_CHANGE_TRIGGER,
        "changes": reasons,
        "previous_run_id": str(latest.id),
    }
    run_type = contract.entity_type_name
    outcome = request_automatic_run(
        session,
        tenant_id=contract.tenant_id,
        project_id=project_id,
        contract=contract,
        actor_id=actor_id,
        trigger=trigger,
        details={"entity_type": run_type},
    )
    details = outcome.details
    if details.get("outcome") == "skipped":
        error = str(details.get("detail") or details.get("reason"))
        record_unstartable_request(
            session,
            contract=contract,
            project_id=project_id,
            actor_id=actor_id,
            trigger=trigger,
            error=error,
        )
        logger.warning(
            "resolution policy for %s in project %s changed (%s) but the run cannot start: %s",
            run_type,
            project_id,
            ", ".join(reasons),
            error,
        )
        return None
    if details.get("outcome") != "enqueued":
        return None
    logger.info(
        "requested resolution run %s for %s in project %s: %s",
        details["resolution_run_id"],
        run_type,
        project_id,
        ", ".join(reasons),
    )
    return uuid.UUID(details["resolution_run_id"])


def _policy_changes(
    session: Session,
    *,
    contract: EntityResolutionContract,
    project_id: uuid.UUID,
    latest: EntityResolutionRun,
) -> list[str]:
    scope = candidate_type_scope(
        session,
        tenant_id=contract.tenant_id,
        project_id=project_id,
        entity_type=contract.entity_type_name,
    )
    if scope.is_empty:
        if not resolves_operational_type(contract):
            return []
        scope = single_type_scope(contract.entity_type_name)
    reasons: list[str] = []
    if (
        latest.contract_id != contract.id
        and _active_entity_count_for_scope(
            session, tenant_id=contract.tenant_id, project_id=project_id, scope=scope
        )
        > 0
    ):
        reasons.append(CONTRACT_CHANGED)
    if _ran_under_older_fs_revision(contract, latest) and live_stale_fs_rejections_exist(
        session,
        tenant_id=contract.tenant_id,
        project_id=project_id,
        entity_type_name=contract.entity_type_name,
        scope=scope,
    ):
        reasons.append(FS_REVISION_CHANGED)
    return reasons


def record_unstartable_request(
    session: Session,
    *,
    contract: EntityResolutionContract,
    project_id: uuid.UUID,
    actor_id: uuid.UUID | None,
    trigger: dict[str, object],
    error: str,
) -> None:
    """The request, closed as promotion closes one whose contract cannot run.

    It is what the operator sees in the type's run history, and, as the type's
    latest root run under this contract and revision, what stops the next tick
    from asking again.
    """

    request = EntityResolutionRun(
        tenant_id=contract.tenant_id,
        project_id=project_id,
        contract_id=contract.id,
        contract_version=contract.version,
        entity_type_name=contract.entity_type_name,
        status=RESOLUTION_RUN_PENDING,
        created_by=actor_id,
        counts={},
        metadata_json={
            **fs_revision_run_metadata(),
            REQUESTED_METADATA_KEY: {"trigger": trigger},
        },
    )
    session.add(request)
    session.flush()
    close_pending_request(
        session,
        request,
        status=RESOLUTION_RUN_FAILED,
        detail={"reason": SKIP_CONTRACT_CANNOT_RUN},
        error_text=error,
    )


__all__ = [
    "CONTRACT_CHANGED",
    "FS_REVISION_CHANGED",
    "POLICY_CHANGE_TRIGGER",
    "request_runs_for_policy_changes",
]
