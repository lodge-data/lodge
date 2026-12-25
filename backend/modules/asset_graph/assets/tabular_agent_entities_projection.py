"""Projection-run bookkeeping for the tabular row-agent asset."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from typing import Any

from backend.models.tables.data_tables import DataTable
from backend.modules.asset_graph.assets.tabular_agent_entities_control import RowAgentExecution
from backend.modules.assets import AssetKind
from backend.modules.ontology.asset_contracts.service import (
    CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
)
from backend.modules.ontology.inferred_relationships.projectors import (
    InferredRelationshipProjectionSummary,
    run_inferred_relationship_projection_stage,
)
from backend.modules.ontology.projection.contract import (
    PROJECTION_RUN_STATUS_BLOCKED,
    PROJECTION_RUN_STATUS_FAILED,
    complete_projection_run,
    mark_projection_stage,
    start_projection_run,
)
from backend.modules.ontology.projection.runner import (
    CONTEXT_TRIGGER_KIND,
    DEFAULT_PROJECTION_STAGE_ORDER,
    PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS,
    PROJECTION_STAGE_ENTITY,
    PROJECTION_STAGE_ENTITY_RESOLUTION,
    PROJECTION_STAGE_GRAPH_WRITES,
    PROJECTION_STAGE_INFERRED_RELATIONSHIPS,
    PROJECTION_STAGE_PROFILE,
    PROJECTION_STAGE_REVIEW,
    PROJECTION_STAGE_STALE_CLEANUP,
    default_projection_stage_statuses,
    resolve_projection_policy,
)
from backend.modules.ontology.tabular_mapping.projectors.agent_entity import (
    TABULAR_AGENT_ENTITY_PROJECTOR_KEY,
    tabular_agent_entity_projector_id,
    tabular_agent_entity_write_scope,
)


def row_agent_request_proof(session, datatable: DataTable, contract) -> dict[str, Any]:
    policy = resolve_projection_policy(
        session,
        tenant_id=datatable.tenant_id,
        project_id=datatable.project_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=datatable.id,
        target_asset_key="tabular_ontology",
        fallback_mode=getattr(datatable, "downstream_policy", None),
    )
    if policy.stage_order != DEFAULT_PROJECTION_STAGE_ORDER:
        raise ValueError("Row-agent extraction requires the standard projection stage order")
    proof = {
        "policy_id": policy.policy_id,
        "projection_policy_mode": policy.mode,
        "projection_policy_metadata": dict(policy.policy_row.metadata_json or {})
        if policy.policy_row
        else {},
        "projection_stage_order": list(policy.stage_order),
        "projection_checkpoint_asset_keys": list(policy.checkpoint_asset_keys),
        "source_transaction_id": str(datatable.live_transaction_id)
        if datatable.live_transaction_id
        else None,
        "source_archive_key": datatable.archived_parquet_key,
        "source_columns": datatable.columns,
        "source_pk_columns": datatable.pk_columns,
        "ontology_contract": contract.to_dict(),
    }
    proof["row_agent_request_fingerprint"] = hashlib.sha256(
        json.dumps(proof, sort_keys=True, default=str).encode()
    ).hexdigest()
    return proof


def start_row_agent_projection_run(
    session,
    *,
    context,
    datatable: DataTable,
    contract,
    execution_metadata: dict[str, Any] | None = None,
    request_proof: dict[str, Any] | None = None,
):
    metadata = context.metadata if isinstance(context.metadata, Mapping) else {}
    proof = request_proof or row_agent_request_proof(session, datatable, contract)
    stage_order = tuple(proof["projection_stage_order"])
    materialization = latest_source_materialization(
        session,
        kind=AssetKind.DATATABLE,
        asset_id=datatable.id,
        tenant_id=datatable.tenant_id,
    )
    raw_policy_id = proof["policy_id"]
    projection_run, _projection_envelope = start_projection_run(
        session,
        tenant_id=datatable.tenant_id,
        project_id=datatable.project_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=datatable.id,
        source_materialization_id=materialization.id if materialization else None,
        policy_id=str(raw_policy_id) if raw_policy_id else None,
        trigger_kind=str(metadata.get(CONTEXT_TRIGGER_KIND) or "tabular_agent_entities"),
        projector_id=tabular_agent_entity_projector_id(datatable.id),
        write_scope=tabular_agent_entity_write_scope(datatable.id),
        metadata={
            **proof,
            **(execution_metadata or {}),
            "entity_projector_key": TABULAR_AGENT_ENTITY_PROJECTOR_KEY,
        },
        stage_statuses=default_projection_stage_statuses(stage_order),
    )
    return projection_run


def complete_row_agent_projection_run(
    session,
    *,
    projection_run,
    contract,
    row_count: int,
    totals: dict[str, Any],
    cleanup: dict[str, int],
    execution: RowAgentExecution | None = None,
) -> None:
    if execution:
        execution.check()
    created = int(totals.get("created", 0) or 0)
    merged = int(totals.get("merged", 0) or 0)
    reused = int(totals.get("reused", 0) or 0)
    needs_review = int(totals.get("needs_review", 0) or 0)
    failed_batches = list(totals.get("failed_batches") or [])
    entity_ids = [str(item) for item in totals.get("entity_ids") or []]
    entity_count = created + merged + reused
    _mark_pre_relationship_stages(
        session,
        projection_run=projection_run,
        row_count=row_count,
        created=created,
        merged=merged,
        reused=reused,
        needs_review=needs_review,
        failed_batches=failed_batches,
        entity_ids=entity_ids,
        totals=totals,
        execution=execution,
    )
    inference_summary = _run_relationship_stage(
        session,
        projection_run=projection_run,
        contract=contract,
        needs_review=needs_review,
        execution=execution,
        failed_batches=failed_batches,
    )
    _finish_projection_run(
        session,
        projection_run=projection_run,
        entity_count=entity_count,
        created=created,
        merged=merged,
        reused=reused,
        needs_review=needs_review,
        failed_batches=failed_batches,
        entity_ids=entity_ids,
        inference_summary=inference_summary,
        cleanup=cleanup,
    )


def _mark_pre_relationship_stages(
    session,
    *,
    projection_run,
    row_count: int,
    created: int,
    merged: int,
    reused: int,
    needs_review: int,
    failed_batches: list[Any],
    entity_ids: list[str],
    totals: dict[str, Any],
    execution: RowAgentExecution | None = None,
) -> None:
    entity_count = created + merged + reused
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_ENTITY,
        status="completed" if not failed_batches else "completed_with_errors",
        details={
            "rows": row_count,
            "entities_created": created,
            "entities_merged": merged,
            "entities_reused": reused,
            "failed_batches": failed_batches,
            "agent_pipeline_run_id": str(totals.get("run_id") or ""),
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_ENTITY_RESOLUTION,
        status="needs_review" if needs_review else "completed",
        details={
            "needs_review": needs_review,
            "resolved_without_review": max(entity_count - needs_review, 0),
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_PROFILE,
        status="completed",
        details={
            "profiles_available": len(entity_ids),
            "source": "row-agent commit embeds and profile refresh",
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_DETERMINISTIC_RELATIONSHIPS,
        status="skipped",
        details={"reason": "row-agent projection has no deterministic mapping joins"},
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_INFERRED_RELATIONSHIPS,
        status="pending",
        details={"reason": "waiting for relationship inference preconditions"},
    )
    if execution:
        execution.guard(session, lock=True)
    session.commit()


def _run_relationship_stage(
    session,
    *,
    projection_run,
    contract,
    needs_review: int,
    execution: RowAgentExecution | None = None,
    failed_batches: list[Any] | None = None,
):
    if execution:
        execution.check()
    inference_summary = InferredRelationshipProjectionSummary(
        skipped_reason="relationships disabled by ontology contract"
    )
    if failed_batches:
        return InferredRelationshipProjectionSummary(
            skipped_reason="entity extraction failed before relationship inference"
        )
    if needs_review:
        return InferredRelationshipProjectionSummary(
            skipped_reason="entity resolution decisions need review before relationships run"
        )
    if contract.mode != CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS:
        return inference_summary
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_INFERRED_RELATIONSHIPS,
        status="running",
        details={"reason": "project inferred relationship projection is running"},
    )
    if execution:
        execution.guard(session, lock=True)
    session.commit()
    return run_inferred_relationship_projection_stage(
        session,
        tenant_id=projection_run.tenant_id,
        project_id=projection_run.project_id,
        projection_run=projection_run,
        actor_id=projection_run.actor_id,
    )


def _finish_projection_run(
    session,
    *,
    projection_run,
    entity_count: int,
    created: int,
    merged: int,
    reused: int,
    needs_review: int,
    failed_batches: list[Any],
    entity_ids: list[str],
    inference_summary,
    cleanup: dict[str, int],
) -> None:
    inference_unavailable = bool(
        inference_summary.has_enabled_projectors and inference_summary.skipped_reason
    )
    inference_failed = bool(inference_summary.model_failures)
    inference_needs_review = int(inference_summary.needs_review)
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_INFERRED_RELATIONSHIPS,
        status="failed"
        if inference_failed or inference_unavailable
        else inference_summary.stage_status,
        details=inference_summary.stage_details(),
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_REVIEW,
        status="needs_review" if needs_review or inference_needs_review else "completed",
        details={
            "resolution_decisions_needing_review": needs_review,
            "relationship_proposals_needing_review": inference_summary.needs_review,
            "relationship_proposals_created": inference_summary.proposals_created,
            "relationship_proposals_refreshed": inference_summary.proposals_refreshed,
            "relationship_proposals_suppressed": inference_summary.proposals_suppressed,
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_GRAPH_WRITES,
        status="completed",
        details={
            "entities": entity_count,
            "auto_accepted_inferred_relationships": inference_summary.auto_accepted,
        },
    )
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_STALE_CLEANUP,
        status="completed",
        details=cleanup,
    )
    if needs_review or inference_needs_review:
        status = PROJECTION_RUN_STATUS_BLOCKED
        failure_summary = "Entity or relationship decisions need review"
    elif inference_unavailable:
        status = PROJECTION_RUN_STATUS_FAILED
        failure_summary = inference_summary.skipped_reason
    elif failed_batches or inference_failed:
        status = "completed_with_errors"
        failure_summary = "Entity extraction or relationship inference failed"
    else:
        status = "completed"
        failure_summary = None
    complete_projection_run(
        session,
        projection_run,
        status=status,
        failure_summary=failure_summary,
        metadata={
            "entity_count": entity_count,
            "entities_created": created,
            "entities_merged": merged,
            "entities_reused": reused,
            "failed_batch_count": len(failed_batches),
            "needs_review": needs_review,
            "relationship_needs_review": inference_needs_review,
            "relationship_model_failures": inference_summary.model_failures,
            "entity_ids": entity_ids,
            "inferred_relationship_proposals_created": inference_summary.proposals_created,
            "inferred_relationship_auto_accepted": inference_summary.auto_accepted,
            "cleanup": cleanup,
        },
    )
    session.flush()


def fail_row_agent_projection_run(
    session,
    projection_run,
    message: str,
    *,
    cleanup: dict[str, int],
) -> None:
    mark_projection_stage(
        session,
        projection_run,
        stage=PROJECTION_STAGE_ENTITY,
        status=PROJECTION_RUN_STATUS_FAILED,
        details={"error": message, "cleanup": cleanup},
    )
    complete_projection_run(
        session,
        projection_run,
        status=PROJECTION_RUN_STATUS_FAILED,
        failure_summary=message,
        metadata={"cleanup": cleanup},
    )
    session.commit()


def latest_source_materialization(session, *, kind: AssetKind, asset_id: uuid.UUID, tenant_id):
    from backend.modules.lineage import latest_materialization

    return latest_materialization(
        session,
        asset_kind=kind,
        asset_id=asset_id,
        tenant_id=tenant_id,
    )
