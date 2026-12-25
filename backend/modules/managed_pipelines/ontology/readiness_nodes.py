"""Scheduler integration for DataTable ontology completion barriers."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlmodel import Session

from backend.models.pipelines import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.tables.data_tables import DataTable
from backend.modules.managed_pipelines.ontology.policy_fingerprint import (
    current_table_policy_fingerprint,
)
from backend.modules.managed_pipelines.ontology.readiness import (
    READINESS_ROLE,
    advance_mapping_request,
    cancel_owned_requests,
    prepare_table_requests,
)
from backend.modules.managed_pipelines.runs.state import mark_node_failed
from backend.modules.managed_pipelines.service import ManagedPipelineValidationError


def start_node_readiness(
    session: Session, node: ManagedPipelineRunNode, table: DataTable, now: datetime
) -> None:
    run = session.get(ManagedPipelineRun, node.run_id)
    if run is None:
        raise ManagedPipelineValidationError("Pipeline run disappeared")
    node.output_assets = [
        *(node.output_assets or []),
        *prepare_table_requests(session, run=run, table=table, node_key=node.node_key),
    ]
    node.status = "running"
    node.completed_at = None
    reconcile_node_readiness(session, run, node, now)


def reconcile_node_readiness(
    session: Session, run: ManagedPipelineRun, node: ManagedPipelineRunNode, now: datetime
) -> None:
    evidence = [item for item in node.output_assets or [] if item.get("role") == READINESS_ROLE]
    if not evidence:
        mark_node_failed(node, now=now, message="Ontology completion evidence disappeared")
        session.add(node)
        return
    fingerprints = {
        table_id: current_table_policy_fingerprint(session, run, uuid.UUID(table_id))
        for table_id in {
            item["source_asset_id"] for item in evidence if item.get("requested_options")
        }
    }
    updated = [
        advance_mapping_request(
            session,
            run=run,
            evidence=item,
            current_policy_fingerprint=fingerprints.get(item["source_asset_id"]),
        )
        for item in evidence
    ]
    node.output_assets = [
        item for item in node.output_assets or [] if item.get("role") != READINESS_ROLE
    ] + updated
    failure = next((item for item in updated if item["status"] in {"failed", "cancelled"}), None)
    if failure:
        cancel_owned_requests(session, run=run, assets=updated)
        mark_node_failed(
            node,
            now=now,
            message=failure.get("reason") or "Ontology materialization failed",
            status=failure["status"],
        )
    elif all(item["status"] == "completed" for item in updated):
        node.status = "succeeded"
        node.completed_at = now
        node.counts = {
            **(node.counts or {}),
            "phase": "complete",
            "ontology_completed": len(updated),
        }
    else:
        node.status = "running"
        node.completed_at = None
        node.counts = {
            **(node.counts or {}),
            "phase": "ontology_materialization",
            "phase_label": "Building ontology",
            "ontology_completed": sum(item["status"] == "completed" for item in updated),
            "ontology_total": len(updated),
        }
    session.add(node)
