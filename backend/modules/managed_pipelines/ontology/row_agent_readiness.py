"""Immutable row-agent output proof and ownership-aware pipeline waiting."""

from __future__ import annotations

import copy
import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import is_main_owned, main_owned_clause
from backend.models.assets.graph_executions import AssetGraphExecution
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.pipelines import ManagedPipelineRun
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_graph.dispatch import enqueue_asset_execution
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError
from backend.modules.ontology.tabular_mapping.projectors.agent_entity import (
    tabular_agent_entity_projector_id,
)


def row_agent_request(
    session: Session, *, run: ManagedPipelineRun, table: DataTable, node_key: str, contract: Any
) -> dict[str, Any]:
    from backend.modules.asset_graph.assets.tabular_agent_entities_projection import (
        row_agent_request_proof,
    )
    from backend.modules.managed_pipelines.ontology.readiness import READINESS_ROLE

    if table.tenant_id != run.tenant_id or table.project_id != run.project_id:
        raise ManagedPipelineValidationError("Row-agent source is outside pipeline scope")
    if (
        not is_main_owned(table)
        or not is_main_owned(run)
        or current_project_branch_id() is not None
    ):
        raise ManagedPipelineValidationError(
            "Row-agent ontology extraction is supported on Main only"
        )
    return {
        "role": READINESS_ROLE,
        "asset_kind": "ontology_projection_run",
        "source_asset_id": str(table.id),
        "node_key": node_key,
        "status": "pending",
        "request_proof": copy.deepcopy(row_agent_request_proof(session, table, contract)),
    }


def advance_row_agent_request(
    session: Session, *, run: ManagedPipelineRun, evidence: dict[str, Any]
) -> dict[str, Any]:
    from backend.modules.asset_graph.assets.tabular_agent_entities_projection import (
        row_agent_request_proof,
    )
    from backend.modules.assets import AssetKind
    from backend.modules.ontology.asset_contracts.service import compile_ontology_contract

    result = copy.deepcopy(evidence)
    if result["status"] in {"completed", "failed", "cancelled"}:
        return result
    table = session.get(DataTable, uuid.UUID(result["source_asset_id"]))
    if (
        table is None
        or table.tenant_id != run.tenant_id
        or table.project_id != run.project_id
        or not is_main_owned(table)
        or not is_main_owned(run)
        or current_project_branch_id() is not None
    ):
        return _fail(result, "Row-agent source is no longer in the admitted Main scope")
    contract = compile_ontology_contract(
        session,
        project_id=run.project_id,
        source_asset_kind=AssetKind.DATATABLE,
        source_asset_id=table.id,
        target_asset_key="tabular_ontology",
    )
    try:
        current_proof = row_agent_request_proof(session, table, contract)
    except ValueError as exc:
        return _fail(result, str(exc))
    if current_proof != result["request_proof"]:
        return _fail(result, "Row-agent source or ontology policy changed after admission")
    proof = session.exec(
        select(OntologyProjectionRun)
        .where(
            OntologyProjectionRun.tenant_id == run.tenant_id,
            OntologyProjectionRun.project_id == run.project_id,
            main_owned_clause(OntologyProjectionRun),
            OntologyProjectionRun.source_asset_kind == "datatable",
            OntologyProjectionRun.source_asset_id == table.id,
            OntologyProjectionRun.projector_id == tabular_agent_entity_projector_id(table.id),
        )
        .order_by(
            col(OntologyProjectionRun.started_at).desc(), col(OntologyProjectionRun.id).desc()
        )
        .limit(1)
    ).first()
    matches = proof is not None and all(
        proof.metadata_json.get(key) == value for key, value in result["request_proof"].items()
    )
    if (
        matches
        and proof is not None
        and proof.status == "completed"
        and proof.completed_at is not None
    ):
        result.update(
            status="completed", asset_id=str(proof.id), reason="Ontology outputs committed"
        )
        return result
    execution = _execution(session, run, table)
    if execution is not None and execution.status in {"queued", "running"}:
        result.update(asset_graph_execution_id=str(execution.id), status="running")
        if execution.last_started_at is not None:
            result.update(
                asset_graph_execution_attempt=execution.attempts,
                asset_graph_execution_started_at=_iso(execution.last_started_at),
            )
        if matches and proof is not None:
            result["asset_id"] = str(proof.id)
        return result
    if result.get("asset_graph_execution_id") and result.get("dispatched_request"):
        if (
            matches
            and proof is not None
            and proof.status in {"failed", "blocked", "completed_with_errors", "cancelled"}
        ):
            return _fail(
                result, proof.failure_summary or f"Row-agent ontology ended as {proof.status}"
            )
        if execution is None or execution.status in {"dead_letter", "cancelled"}:
            return _fail(
                result,
                execution.last_error
                if execution and execution.last_error
                else "Row-agent execution ended without completed ontology proof",
            )
        return _fail(
            result, "Row-agent execution finished without the required completed ontology proof"
        )
    owner_token = f"pipeline:{run.id}:{uuid.uuid4().hex[:16]}"
    execution = enqueue_asset_execution(
        session,
        "tabular_agent_entities",
        partition_key=str(table.id),
        tenant_id=run.tenant_id,
        source=owner_token,
    )
    session.flush()
    result.update(
        asset_graph_execution_id=str(execution.id),
        status="running",
        dispatched_request=execution.source == owner_token,
        queue_owner=owner_token if execution.source == owner_token else None,
    )
    return result


def cancel_row_agent_request(
    session: Session, *, run: ManagedPipelineRun, evidence: dict[str, Any]
) -> None:
    from backend.modules.managed_pipelines.ontology.readiness import _shared_waiter

    table = session.get(DataTable, uuid.UUID(evidence["source_asset_id"]))
    if table is None or table.tenant_id != run.tenant_id or table.project_id != run.project_id:
        return
    execution = _execution(session, run, table)
    if execution is None or str(execution.id) != evidence.get("asset_graph_execution_id"):
        return
    token = evidence.get("queue_owner")
    if (
        not isinstance(token, str)
        or not token.startswith(f"pipeline:{run.id}:")
        or execution.source != token
        or execution.status not in {"queued", "running"}
        or execution.pending_trigger_event_at is not None
    ):
        return
    if _shared_waiter(session, run, str(execution.id), field="asset_graph_execution_id"):
        return
    execution.cancel_requested_at = datetime.now(timezone.utc)
    if execution.status == "queued":
        execution.status = "cancelled"
    session.add(execution)


def _execution(
    session: Session, run: ManagedPipelineRun, table: DataTable
) -> AssetGraphExecution | None:
    from backend.modules.asset_graph.dispatch.execution_lock import (
        execution_dedupe_key,
        lock_execution_dedupe,
    )

    lock_execution_dedupe(
        session, execution_dedupe_key("tabular_agent_entities", str(table.id), run.tenant_id)
    )
    return session.exec(
        select(AssetGraphExecution)
        .where(
            AssetGraphExecution.tenant_id == run.tenant_id,
            main_owned_clause(AssetGraphExecution),
            AssetGraphExecution.asset_key == "tabular_agent_entities",
            AssetGraphExecution.partition_key == str(table.id),
        )
        .with_for_update()
    ).first()


def _iso(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.isoformat()


def _fail(result: dict[str, Any], reason: str) -> dict[str, Any]:
    result.update(status="failed", reason=reason)
    return result
