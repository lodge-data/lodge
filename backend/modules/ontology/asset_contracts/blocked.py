"""Blocked projection recorder for ontology contracts.

A source whose contract is incomplete is blocked on every refresh until
someone configures it. One run records that standing block: while the source's
latest run is the same block, a refresh adds to its count instead of writing
another run and raising another warning. Anything else in between (a completed
projection, a different blocker) starts a new run.
"""

from __future__ import annotations

import uuid
from typing import Any, Mapping

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.base import utcnow
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.types import OntologyAssetContract
from backend.modules.ontology.asset_contracts.utils import _asset_kind_from_event, _optional_uuid
from backend.modules.ontology.projection.contract import (
    PROJECTION_RUN_STATUS_BLOCKED,
    complete_projection_run,
    mark_projection_stage,
    start_projection_run,
)
from backend.modules.ontology.projection.runner import (
    DEFAULT_PROJECTION_STAGE_ORDER,
    default_projection_stage_statuses,
)
from backend.modules.ontology.status import (
    ONTOLOGY_EVENT_CONTRACT_INCOMPLETE,
    emit_ontology_status_event,
)

BLOCKED_PROJECTOR_ID = "ontology_contract"
# How many refreshes this standing block covers, the first included. The run's
# started_at is when the block began; LAST_BLOCKED_AT_KEY is its latest refresh.
REPEAT_COUNT_KEY = "blocked_refresh_count"
LAST_BLOCKED_AT_KEY = "last_blocked_at"


def record_blocked_ontology_projection(
    session: Session,
    *,
    event: DomainEvent,
    contract: OntologyAssetContract,
) -> OntologyProjectionRun | None:
    if event.asset_id is None or event.project_id is None:
        return None
    try:
        source_kind = _asset_kind_from_event(event)
    except ValueError:
        return None
    materialization_id = _optional_uuid((event.payload or {}).get("materialization_id"))
    return record_blocked_ontology_projection_for_asset(
        session,
        tenant_id=event.tenant_id,
        project_id=event.project_id,
        source_asset_kind=source_kind,
        source_asset_id=event.asset_id,
        source_materialization_id=materialization_id,
        trigger_kind="event",
        actor_id=event.actor_id,
        contract=contract,
    )


def record_blocked_ontology_projection_for_asset(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    source_asset_kind: AssetKind,
    source_asset_id: uuid.UUID,
    contract: OntologyAssetContract,
    source_materialization_id: uuid.UUID | None = None,
    trigger_kind: str = "event",
    actor_id: uuid.UUID | None = None,
    metadata: Mapping[str, Any] | None = None,
) -> OntologyProjectionRun:
    write_scope = (
        f"contract:{source_asset_kind.value}:{source_asset_id}:{contract.target_asset_key}"
    )
    standing = _standing_block(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        source_asset_kind=source_asset_kind,
        source_asset_id=source_asset_id,
        write_scope=write_scope,
        blockers=list(contract.blocking_errors),
    )
    if standing is not None:
        _record_repeat(
            standing,
            trigger_kind=trigger_kind,
            source_materialization_id=source_materialization_id,
        )
        session.flush()
        return standing
    run, _envelope = start_projection_run(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        source_asset_kind=source_asset_kind,
        source_asset_id=source_asset_id,
        source_materialization_id=source_materialization_id,
        policy_id=f"contract:{contract.target_asset_key}",
        trigger_kind=trigger_kind,
        projector_id=BLOCKED_PROJECTOR_ID,
        write_scope=write_scope,
        actor_id=actor_id,
        metadata={
            "projection_stage_order": list(DEFAULT_PROJECTION_STAGE_ORDER),
            "ontology_contract": contract.to_dict(),
            "contract_blockers": list(contract.blocking_errors),
            **dict(metadata or {}),
        },
        stage_statuses=default_projection_stage_statuses(),
    )
    mark_projection_stage(
        session,
        run,
        stage="entity_projection",
        status="blocked",
        details={"reasons": list(contract.blocking_errors)},
    )
    for stage in DEFAULT_PROJECTION_STAGE_ORDER:
        if stage == "entity_projection":
            continue
        mark_projection_stage(
            session,
            run,
            stage=stage,
            status="skipped",
            details={"reason": "ontology contract blocked before projection"},
        )
    complete_projection_run(
        session,
        run,
        status=PROJECTION_RUN_STATUS_BLOCKED,
        failure_summary="Ontology contract incomplete",
    )
    emit_ontology_status_event(
        session,
        tenant_id=tenant_id,
        project_id=project_id,
        actor_id=actor_id,
        verb=ONTOLOGY_EVENT_CONTRACT_INCOMPLETE,
        asset_kind=source_asset_kind.value,
        asset_id=source_asset_id,
        severity="warning",
        title="Ontology contract incomplete",
        message="Ontology is blocked because required contract configuration is missing.",
        payload={
            "projection_run_id": str(run.id),
            "target_asset_key": contract.target_asset_key,
            "contract_mode": contract.mode,
            "contract_blockers": list(contract.blocking_errors),
        },
    )
    return run


def _standing_block(
    session: Session,
    *,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    source_asset_kind: AssetKind,
    source_asset_id: uuid.UUID,
    write_scope: str,
    blockers: list[str],
) -> OntologyProjectionRun | None:
    """The source's latest projection run, locked, when it is this same block.

    Equality rather than IS NOT DISTINCT FROM keeps the lookup on
    ix_ontology_projection_runs_source. The lock serializes concurrent
    refreshes of one source so none loses its count.
    """

    latest = session.exec(
        select(OntologyProjectionRun)
        .where(_equal_or_null(col(OntologyProjectionRun.tenant_id), tenant_id))
        .where(OntologyProjectionRun.source_asset_kind == source_asset_kind.value)
        .where(OntologyProjectionRun.source_asset_id == source_asset_id)
        .where(OntologyProjectionRun.project_id == project_id)
        .where(
            _equal_or_null(
                col(OntologyProjectionRun.project_branch_id), current_project_branch_id()
            )
        )
        .order_by(
            col(OntologyProjectionRun.started_at).desc(), col(OntologyProjectionRun.id).desc()
        )
        .limit(1)
        .with_for_update()
    ).first()
    if (
        latest is None
        or latest.status != PROJECTION_RUN_STATUS_BLOCKED
        or latest.projector_id != BLOCKED_PROJECTOR_ID
        or latest.write_scope != write_scope
        or (latest.metadata_json or {}).get("contract_blockers") != blockers
    ):
        return None
    return latest


def _equal_or_null(column: Any, value: uuid.UUID | None) -> Any:
    return column.is_(None) if value is None else column == value


def _record_repeat(
    run: OntologyProjectionRun,
    *,
    trigger_kind: str,
    source_materialization_id: uuid.UUID | None,
) -> None:
    metadata = dict(run.metadata_json or {})
    metadata[REPEAT_COUNT_KEY] = int(metadata.get(REPEAT_COUNT_KEY) or 1) + 1
    metadata[LAST_BLOCKED_AT_KEY] = utcnow().isoformat()
    metadata["last_trigger_kind"] = trigger_kind
    metadata["last_source_materialization_id"] = (
        str(source_materialization_id) if source_materialization_id else None
    )
    run.metadata_json = metadata


__all__ = [
    "BLOCKED_PROJECTOR_ID",
    "LAST_BLOCKED_AT_KEY",
    "REPEAT_COUNT_KEY",
    "record_blocked_ontology_projection",
    "record_blocked_ontology_projection_for_asset",
]
