"""Append audited corrections to stale closeout receipts without replaying work."""

from __future__ import annotations

import uuid
from typing import Any, TypeVar

from sqlalchemy import text
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.core.utils.datetime import to_aware_utc
from backend.models.assets.edges import EmitterEnvelope
from backend.models.assets.materializations import AssetMaterialization
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event, publish_and_persist
from backend.modules.lineage import record_materialization
from backend.modules.lineage.materialization_contract import build_materialization_event_payload
from backend.modules.ontology.tabular_mapping.projectors.entity import tabular_entity_projector_id

T = TypeVar("T")

COUNTERS = ("row_count", "entity_count", "relationship_count", "failed_row_count")
CORRECTION_VERB = "ontology.tabular.materialization_receipt.corrected"


def _require_scope(row: T | None, run: TabularOntologyMaterializationRun) -> T:
    if row is None or any(
        getattr(row, key, None) != getattr(run, key)
        for key in ("tenant_id", "project_id", "project_branch_id")
    ):
        raise ValueError("closeout evidence is outside the completed run scope")
    return row


def correct_closeout_receipt(
    session: Session,
    *,
    run_id: uuid.UUID,
    receipt_id: uuid.UUID,
    event_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_id: uuid.UUID,
    reason: str,
    apply: bool = False,
) -> dict[str, Any]:
    """Preview by default; callers commit a successful apply transaction.

    This privileged operator procedure requires exact receipt/event identities.
    Existing records and projection ownership remain unchanged. The correction
    event is distinct from materialization completion and cannot replay it.
    """
    if not reason.strip() or len(reason) > 1000:
        raise ValueError("reason must contain 1..1000 characters")
    run = session.scalars(
        select(TabularOntologyMaterializationRun)
        .where(
            col(TabularOntologyMaterializationRun.id) == run_id,
            col(TabularOntologyMaterializationRun.tenant_id).is_not_distinct_from(tenant_id),
            col(TabularOntologyMaterializationRun.project_id) == project_id,
        )
        .execution_options(include_all_project_branches=True)
    ).one_or_none()
    if run is None:
        raise ValueError("run does not belong to the requested tenant and project")
    with project_branch_scope(run.project_branch_id):
        if apply:
            # Same admission key as materialization dispatch, serializing repairs
            # with each other and with a newer materialization of this mapping.
            admitted_mapping = run.mapping_id
            session.execute(
                text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                {"key": f"tabular-materialization:mapping:{run.mapping_id}"},
            )
            session.refresh(run)
            if (
                run.mapping_id != admitted_mapping
                or run.tenant_id != tenant_id
                or run.project_id != project_id
            ):
                raise ValueError("run scope changed during admission")
        return _correct_scoped_receipt(
            session, run=run, receipt_id=receipt_id, event_id=event_id, reason=reason, apply=apply
        )


def _correct_scoped_receipt(
    session: Session,
    *,
    run: TabularOntologyMaterializationRun,
    receipt_id: uuid.UUID,
    event_id: uuid.UUID,
    reason: str,
    apply: bool,
) -> dict[str, Any]:
    if run.status not in {"completed", "completed_with_errors"} or run.completed_at is None:
        raise ValueError("receipt correction requires a completed run")
    latest = session.scalars(
        select(TabularOntologyMaterializationRun.id)
        .where(
            col(TabularOntologyMaterializationRun.mapping_id) == run.mapping_id,
            col(TabularOntologyMaterializationRun.tenant_id).is_not_distinct_from(run.tenant_id),
            col(TabularOntologyMaterializationRun.project_id) == run.project_id,
            col(TabularOntologyMaterializationRun.project_branch_id).is_not_distinct_from(
                run.project_branch_id
            ),
        )
        .order_by(
            col(TabularOntologyMaterializationRun.created_at).desc(),
            col(TabularOntologyMaterializationRun.id).desc(),
        )
        .limit(1)
    ).one()
    if latest != run.id:
        raise ValueError("run was superseded; correction would replace newer closeout evidence")
    mapping = _require_scope(session.get(TabularOntologyMapping, run.mapping_id), run)
    if mapping.status != "active" or mapping.schema_fingerprint != run.schema_fingerprint:
        raise ValueError("mapping changed since the completed run")
    if to_aware_utc(mapping.updated_at) > to_aware_utc(run.completed_at):
        raise ValueError("mapping changed after the completed run")
    table = session.get(DataTable, run.datatable_id)
    if table is None or table.project_id != run.project_id or table.tenant_id != run.tenant_id:
        raise ValueError("source table is outside the completed run scope")
    if (
        table.project_branch_id not in (None, run.project_branch_id)
        or table.archived_at is not None
    ):
        raise ValueError("source table is not visible in the completed run scope")
    if run.source_transaction_id is None or table.live_transaction_id != run.source_transaction_id:
        raise ValueError("source snapshot changed since the completed run")
    if mapping.datatable_id != table.id:
        raise ValueError("mapping source changed")
    receipt = _require_scope(session.get(AssetMaterialization, receipt_id), run)
    event = _require_scope(session.get(DomainEvent, event_id), run)
    if (
        receipt.asset_kind != AssetKind.TABULAR_ONTOLOGY_MAPPING.value
        or receipt.asset_id != mapping.id
    ):
        raise ValueError("receipt belongs to another asset")
    if (
        event.verb != "ontology.tabular.materialized"
        or event.asset_kind != "datatable"
        or event.asset_id != table.id
    ):
        raise ValueError("event is not the source materialization completion")
    old = receipt.metadata_json or {}
    payload = event.payload or {}
    if payload.get("materialization_id") != str(receipt.id):
        raise ValueError("completion event does not reference this receipt")
    if old.get("receipt_correction"):
        raise ValueError("select the original receipt, not a correction")
    expected = {key: getattr(run, key) for key in COUNTERS}
    for key, value in expected.items():
        if type(payload.get(key)) is not int or payload[key] != value or value < 0:
            raise ValueError(f"completed run and event disagree on {key}")
    if (run.failed_row_count == 0) != (run.status == "completed"):
        raise ValueError("completed run status and failure count disagree")
    pins = {
        "run_id": str(run.id),
        "producer_kind": "tabular_ontology",
        "producer_id": str(mapping.id),
        "source_asset_kind": "datatable",
        "source_asset_id": str(table.id),
        "target_asset_kind": "tabular_ontology_mapping",
        "target_asset_id": str(mapping.id),
        "transaction_id": str(run.source_transaction_id),
        "mapping_version": mapping.version,
        "materialization_role": "ontology_mapping",
        "target_mode": "commit_existing",
        "materialization_event_schema": "lodge.materialization.event.v1",
    }
    for key, value in pins.items():
        if old.get(key) != value or payload.get(key) != value:
            raise ValueError(f"receipt/event pin mismatch: {key}")
    if old.get("status") != run.status or old.get("datatable_id") != str(table.id):
        raise ValueError("receipt status or source pin mismatch")
    if payload.get("mapping_id") != str(mapping.id):
        raise ValueError("event mapping pin mismatch")
    projection_id = old.get("ontology_projection_run_id")
    if projection_id != payload.get("ontology_projection_run_id") or not projection_id:
        raise ValueError("receipt/event projection pin mismatch")
    projection = _require_scope(session.get(OntologyProjectionRun, uuid.UUID(projection_id)), run)
    if (
        projection.source_asset_kind != "datatable"
        or projection.source_asset_id != table.id
        or projection.projector_id != tabular_entity_projector_id(mapping.id)
    ):
        raise ValueError("projection source or producer does not match the mapping")
    if (
        projection.status != "completed"
        or projection.completed_at is None
        or (projection.metadata_json or {}).get("tabular_materialization_run_status") != run.status
    ):
        raise ValueError("projection completion disagrees with the completed run")
    if (projection.metadata_json or {}).get("tabular_materialization_run_id") != str(run.id):
        raise ValueError("projection belongs to another run")
    if (projection.metadata_json or {}).get("output_materialization_id") != str(receipt.id):
        raise ValueError("projection does not reference the original receipt")
    corrected = build_materialization_event_payload(
        base={**old, **expected},
        producer_kind="tabular_ontology",
        producer_id=mapping.id,
        materialization_role="ontology_mapping",
        target_asset_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING,
        target_asset_id=mapping.id,
        target_mode="commit_existing",
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        transaction_id=run.source_transaction_id,
    )
    existing = session.scalars(
        select(AssetMaterialization).where(
            col(AssetMaterialization.tenant_id).is_not_distinct_from(run.tenant_id),
            col(AssetMaterialization.project_id) == run.project_id,
            col(AssetMaterialization.project_branch_id).is_not_distinct_from(run.project_branch_id),
            col(AssetMaterialization.asset_kind) == receipt.asset_kind,
            col(AssetMaterialization.asset_id) == receipt.asset_id,
            col(AssetMaterialization.metadata_json)["receipt_correction"][
                "original_receipt_id"
            ].astext
            == str(receipt.id),
        )
    ).one_or_none()
    result = {
        "run_id": str(run.id),
        "original_receipt_id": str(receipt.id),
        "evidence_event_id": str(event.id),
        "previous_counts": {key: old.get(key) for key in COUNTERS},
        "corrected_counts": expected,
    }
    if existing is not None:
        existing_metadata = existing.metadata_json or {}
        correction = existing_metadata["receipt_correction"]
        if correction["evidence_event_id"] != str(event.id) or any(
            existing_metadata.get(k) != v for k, v in {**pins, **expected}.items()
        ):
            raise ValueError("existing correction disagrees with pinned evidence")
        audit = _require_scope(
            session.get(DomainEvent, uuid.UUID(correction["audit_event_id"])), run
        )
        if audit.verb != CORRECTION_VERB or audit.payload.get("corrected_receipt_id") != str(
            existing.id
        ):
            raise ValueError("existing correction is missing its audit event")
        if any(audit.payload.get(k) != v for k, v in result.items()):
            raise ValueError("existing correction audit disagrees with pinned evidence")
        return {**result, "status": "already_corrected", "corrected_receipt_id": str(existing.id)}
    if all(type(old.get(k)) is int and old[k] == v for k, v in expected.items()):
        return {**result, "status": "already_consistent"}
    if not apply:
        return {**result, "status": "correction_required"}
    audit = build_domain_event(
        CORRECTION_VERB,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        asset_kind=receipt.asset_kind,
        asset_id=mapping.id,
        payload={**result, "reason": reason},
    )
    corrected["receipt_correction"] = {
        "schema": "lodge.materialization.receipt_correction.v1",
        "original_receipt_id": str(receipt.id),
        "evidence_event_id": str(event.id),
        "audit_event_id": str(audit.id),
        "reason": reason,
        "previous_counts": result["previous_counts"],
    }
    replacement = record_materialization(
        session,
        asset_kind=AssetKind.TABULAR_ONTOLOGY_MAPPING,
        asset_id=mapping.id,
        tenant_id=run.tenant_id,
        project_id=run.project_id,
        metadata=corrected,
        emitter=EmitterEnvelope(tool_name="tabular_ontology.repair_closeout_receipt"),
    )
    audit.payload = {**audit.payload, "corrected_receipt_id": str(replacement.id)}
    publish_and_persist(session, audit)
    return {
        **result,
        "status": "corrected",
        "corrected_receipt_id": str(replacement.id),
        "audit_event_id": str(audit.id),
    }
