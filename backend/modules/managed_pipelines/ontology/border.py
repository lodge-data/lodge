"""Ontology contract checks at the managed-pipeline output border."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import datetime
from typing import Any

from sqlmodel import Session

from backend.models.pipelines import (
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
)
from backend.modules.asset_graph.core.downstream_policy import DOWNSTREAM_POLICY_PIPELINE_DEFERRED
from backend.modules.assets import AssetKind
from backend.modules.events.bus import build_domain_event
from backend.modules.managed_pipelines.errors import ManagedPipelineAccessRefreshing
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.ontology.asset_contracts.service import (
    CONTRACT_MODE_DISABLED,
    compile_ontology_contract,
    is_unconfigured_document,
    is_unmapped_datatable,
    record_blocked_ontology_projection_for_asset,
)
from backend.modules.permissions.data_access.record_holds import table_held

#: Output-asset role for a pipeline output table that is not on the Data Map yet.
UNMAPPED_TABLE_ROLE = "pipeline_border_unmapped_table"
#: Output-asset role for a pipeline output document not set up for the Data Map yet.
UNCONFIGURED_DOCUMENT_ROLE = "pipeline_border_unconfigured_document"


def terminal_source_asset_refs(
    nodes: list[ManagedPipelineRunNode],
    definition_nodes: Mapping[str, ExecutionNode],
) -> list[tuple[AssetKind, uuid.UUID, str]]:
    consumed_node_keys = {
        str(dep.get("node_key") or "")
        for node in definition_nodes.values()
        if node.enabled
        for dep in node.dependencies or []
        if str(dep.get("node_key") or "") in definition_nodes
    }
    terminal_node_keys = {
        node.node_key
        for node in definition_nodes.values()
        if node.node_key not in consumed_node_keys
    }

    refs: list[tuple[AssetKind, uuid.UUID, str]] = []
    seen: set[tuple[AssetKind, uuid.UUID]] = set()
    for node in nodes:
        if node.status != ManagedPipelineRunStatus.SUCCEEDED.value:
            continue
        if node.node_key not in terminal_node_keys:
            continue
        definition_node = definition_nodes.get(node.node_key)
        if _skips_border_ontology_by_default(definition_node):
            continue
        for asset in node.output_assets or []:
            if not isinstance(asset, dict):
                continue
            try:
                asset_kind = AssetKind(str(asset.get("asset_kind") or ""))
            except ValueError:
                continue
            if asset_kind not in {AssetKind.DATATABLE, AssetKind.DOCUMENT}:
                continue
            asset_id = _coerce_uuid_or_none(asset.get("asset_id"))
            if asset_id is None:
                continue
            key = (asset_kind, asset_id)
            if key in seen:
                continue
            seen.add(key)
            refs.append((asset_kind, asset_id, node.node_key))
    return refs


def _skips_border_ontology_by_default(node: ExecutionNode | None) -> bool:
    if node is None:
        return False
    if node.node_type == "connector_sync":
        if bool((node.config or {}).get("skip_border_ontology")):
            return True
        connector_type = str((node.config or {}).get("connector_type") or "").strip()
        return connector_type == "lodge_project_operations"
    if node.node_type == "datatable_materialization":
        mode = str((node.config or {}).get("mode") or "reference").strip().lower()
        return mode not in {"ontology", "ontology_projection"}
    if node.node_type == "stream_analytics":
        config = node.config or {}
        mode = str(config.get("mode") or "").strip().lower()
        return not bool(config.get("requires_ontology_projection")) and mode not in {
            "ontology",
            "ontology_projection",
        }
    return False


def pipeline_border_ontology_review(
    session: Session,
    run: ManagedPipelineRun,
    nodes: list[ManagedPipelineRunNode],
    definition_nodes: Mapping[str, ExecutionNode],
) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
    """Split the run's outputs into ontology blockers and tables not yet mapped.

    A table nobody has put on the Data Map, or a document nobody has set up for
    extraction, is the normal state right after a first sync, not a broken run,
    so it is reported as a note. A broken or stale mapping, an unreadable
    source, or a half-finished document setup still blocks the run.
    """
    blockers: list[dict[str, Any]] = []
    unmapped: list[dict[str, Any]] = []
    for asset_kind, asset_id, node_key in terminal_source_asset_refs(nodes, definition_nodes):
        _require_table_access(session, asset_kind, asset_id)
        contract = compile_ontology_contract(
            session,
            project_id=run.project_id,
            source_asset_kind=asset_kind,
            source_asset_id=asset_id,
            target_asset_key=contract_target_for_asset_kind(asset_kind),
        )
        if contract.mode == CONTRACT_MODE_DISABLED or not contract.blocking_errors:
            continue
        _require_table_access(session, asset_kind, asset_id)
        not_set_up_role = (
            UNMAPPED_TABLE_ROLE
            if is_unmapped_datatable(contract)
            else UNCONFIGURED_DOCUMENT_ROLE
            if is_unconfigured_document(contract)
            else None
        )
        if not_set_up_role is not None:
            # A note, not an output: the kind is the contract, so run reads do
            # not treat it as a table output that needs a snapshot receipt.
            unmapped.append(
                {
                    "role": not_set_up_role,
                    "node_key": node_key,
                    "asset_kind": "ontology_contract",
                    "asset_id": str(asset_id),
                    "source_asset_kind": asset_kind.value,
                }
            )
            continue
        projection_run = record_blocked_ontology_projection_for_asset(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            source_asset_kind=asset_kind,
            source_asset_id=asset_id,
            contract=contract,
            trigger_kind="pipeline",
            metadata={
                "managed_pipeline_run_id": str(run.id),
                "managed_pipeline_definition_id": str(run.definition_id),
                "terminal_node_key": node_key,
            },
        )
        blockers.append(
            {
                "node_key": node_key,
                "asset_kind": asset_kind.value,
                "asset_id": str(asset_id),
                "ontology_projection_run_id": str(projection_run.id),
                "contract_mode": contract.mode,
                "contract_blockers": list(contract.blocking_errors),
                "contract_components": [component.to_dict() for component in contract.components],
            }
        )
    return blockers, unmapped


def pipeline_border_ontology_dispatches(
    session: Session,
    run: ManagedPipelineRun,
    nodes: list[ManagedPipelineRunNode],
    definition_nodes: Mapping[str, ExecutionNode],
    *,
    now: datetime,
    previous_assets: list[dict[str, Any]] | None = None,
) -> list[dict[str, Any]]:
    from backend.models.tables.data_tables import DataTable
    from backend.models.tables.tabular_ontology import TabularOntologyMapping
    from backend.modules.asset_graph.assets.document_chunks import DOCUMENTS_PARTITION_SPEC
    from backend.modules.asset_graph.core.dynamic_partitions import add_partition_key
    from backend.modules.asset_graph.dispatch import enqueue_asset_execution
    from backend.modules.asset_graph.sensors import SensorDispatchRequest
    from backend.modules.managed_pipelines.ontology.policy_fingerprint import (
        policy_fingerprint,
    )
    from backend.modules.managed_pipelines.ontology.readiness import (
        READINESS_ROLE,
        advance_mapping_request,
        mapping_request,
    )
    from backend.modules.ontology.projection.runner import (
        CONTEXT_TRIGGER_KIND,
        PROJECTION_TRIGGER_PIPELINE,
        projection_request_for_document_entities_event,
        projection_requests_for_datatable_event,
        resolve_projection_policy,
    )

    queued: list[dict[str, Any]] = []
    for asset_kind, asset_id, node_key in terminal_source_asset_refs(nodes, definition_nodes):
        _require_table_access(session, asset_kind, asset_id)
        existing = [
            item
            for item in previous_assets or []
            if item.get("role") == READINESS_ROLE
            and item.get("source_asset_id") == str(asset_id)
            and item.get("node_key") == node_key
        ]
        target_asset_key = contract_target_for_asset_kind(asset_kind)
        policy = resolve_projection_policy(
            session,
            tenant_id=run.tenant_id,
            project_id=run.project_id,
            source_asset_kind=asset_kind,
            source_asset_id=asset_id,
            target_asset_key=target_asset_key,
        )
        contract = compile_ontology_contract(
            session,
            project_id=run.project_id,
            source_asset_kind=asset_kind,
            source_asset_id=asset_id,
            target_asset_key=target_asset_key,
            resolved_policy=policy,
        )
        if asset_kind == AssetKind.DATATABLE and existing:
            current_fingerprint = policy_fingerprint(policy, contract)
            queued.extend(
                advance_mapping_request(
                    session, run=run, evidence=item, current_policy_fingerprint=current_fingerprint
                )
                for item in existing
            )
            continue
        if contract.blocking_errors:
            _require_table_access(session, asset_kind, asset_id)
        if contract.mode == CONTRACT_MODE_DISABLED or contract.blocking_errors:
            if asset_kind == AssetKind.DATATABLE and contract.mode == CONTRACT_MODE_DISABLED:
                queued.append(
                    {
                        "role": READINESS_ROLE,
                        "node_key": node_key,
                        "source_asset_id": str(asset_id),
                        "status": "completed",
                        "reason": "Ontology contract disabled",
                    }
                )
            continue

        verb = (
            "document.chunks.materialized"
            if asset_kind == AssetKind.DOCUMENT
            else "datatable.materialized"
        )
        event = build_domain_event(
            tenant_id=run.tenant_id,
            actor_id=run.actor_id,
            verb=verb,
            asset_kind=asset_kind.value,
            asset_id=asset_id,
            project_id=run.project_id,
            payload={
                "source": "managed_pipeline",
                "downstream_policy": DOWNSTREAM_POLICY_PIPELINE_DEFERRED,
                "materialization_context": {
                    "producer_kind": "managed_pipeline",
                    "managed_pipeline_run_id": str(run.id),
                    "managed_pipeline_definition_id": str(run.definition_id),
                    "terminal_node_key": node_key,
                },
            },
            emitted_at=now,
        )

        requests: tuple[SensorDispatchRequest, ...]
        if asset_kind == AssetKind.DATATABLE:
            requests = projection_requests_for_datatable_event(
                session,
                event,
                target_asset_key=target_asset_key,
                allow_terminal_only=True,
                policy=policy,
            )
        else:
            request = projection_request_for_document_entities_event(
                session,
                event,
                target_asset_key=target_asset_key,
                allow_terminal_only=True,
                policy=policy,
            )
            requests = (request,) if request is not None else ()

        if asset_kind == AssetKind.DATATABLE and not requests:
            _require_table_access(session, asset_kind, asset_id)
            queued.append(
                {
                    "role": READINESS_ROLE,
                    "node_key": node_key,
                    "source_asset_id": str(asset_id),
                    "status": "completed",
                    "reason": "No event-enabled ontology mappings",
                }
            )
        for request in requests:
            if asset_kind == AssetKind.DATATABLE and request.asset_key == "tabular_agent_entities":
                from .row_agent_readiness import advance_row_agent_request, row_agent_request

                table = session.get(DataTable, asset_id)
                if table is None:
                    _require_table_access(session, asset_kind, asset_id)
                    raise ValueError("Pipeline ontology source disappeared")
                evidence = row_agent_request(
                    session, run=run, table=table, node_key=node_key, contract=contract
                )
                queued.append(advance_row_agent_request(session, run=run, evidence=evidence))
                continue
            if asset_kind == AssetKind.DATATABLE and request.asset_key == "tabular_ontology":
                table = session.get(DataTable, asset_id)
                mapping = session.get(TabularOntologyMapping, uuid.UUID(str(request.partition_key)))
                if table is None or mapping is None:
                    _require_table_access(session, asset_kind, asset_id)
                    raise ValueError("Pipeline ontology source or mapping disappeared")
                evidence = mapping_request(
                    session,
                    run=run,
                    table=table,
                    mapping=mapping,
                    node_key=node_key,
                    metadata={
                        **dict(request.metadata or {}),
                        "pipeline_ontology_policy_fingerprint": policy_fingerprint(
                            policy, contract
                        ),
                    },
                )
                queued.append(
                    advance_mapping_request(
                        session,
                        run=run,
                        evidence=evidence,
                        current_policy_fingerprint=policy_fingerprint(policy, contract),
                    )
                )
                continue
            if asset_kind == AssetKind.DOCUMENT and request.partition_key is not None:
                add_partition_key(session, DOCUMENTS_PARTITION_SPEC, request.partition_key)
            metadata = dict(request.metadata or {})
            metadata[CONTEXT_TRIGGER_KIND] = PROJECTION_TRIGGER_PIPELINE
            normalized_request = SensorDispatchRequest(
                asset_key=request.asset_key,
                partition_key=request.partition_key,
                include_upstream=request.include_upstream,
                metadata=metadata,
            )
            execution = enqueue_asset_execution(
                session,
                normalized_request.asset_key,
                partition_key=normalized_request.partition_key,
                source="pipeline_border",
                tenant_id=run.tenant_id,
                now=now,
            )
            queued.append(
                {
                    "node_key": node_key,
                    "asset_kind": asset_kind.value,
                    "asset_id": str(asset_id),
                    "target_asset_key": normalized_request.asset_key,
                    "partition_key": normalized_request.partition_key,
                    "asset_graph_execution_id": str(execution.id),
                    "contract_mode": contract.mode,
                }
            )
    return queued


def contract_target_for_asset_kind(asset_kind: AssetKind) -> str:
    if asset_kind == AssetKind.DOCUMENT:
        return "entities"
    return "tabular_ontology"


def _coerce_uuid_or_none(value: Any) -> uuid.UUID | None:
    if value is None:
        return None
    if isinstance(value, uuid.UUID):
        return value
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError):
        return None


def ontology_dispatch_assets(dispatches: list[dict[str, Any]]) -> list[dict[str, Any]]:
    from backend.modules.managed_pipelines.ontology.readiness import READINESS_ROLE

    return [
        dict(dispatch)
        if dispatch.get("role") == READINESS_ROLE
        else {
            "node_key": dispatch["node_key"],
            "asset_kind": "asset_graph_execution",
            "asset_id": dispatch["asset_graph_execution_id"],
            "asset_graph_execution_id": dispatch["asset_graph_execution_id"],
            "role": "pipeline_border_ontology_dispatch",
            "source_asset_kind": dispatch["asset_kind"],
            "source_asset_id": dispatch["asset_id"],
            "target_asset_key": dispatch["target_asset_key"],
            "partition_key": dispatch["partition_key"],
            "contract_mode": dispatch["contract_mode"],
        }
        for dispatch in dispatches
    ]


def retain_border_outputs(
    previous: list[dict[str, Any]], current: list[dict[str, Any]]
) -> list[dict[str, Any]]:
    """Cancellation retains the exact child receipts already recorded at the border."""
    from backend.modules.managed_pipelines.ontology.readiness import READINESS_ROLE

    present = {(item.get("role"), item.get("node_key"), item.get("asset_id")) for item in current}
    return current + [
        item
        for item in previous
        if item.get("role")
        in {
            READINESS_ROLE,
            "pipeline_border_ontology_dispatch",
            "pipeline_border_ontology_contract",
        }
        and (item.get("role"), item.get("node_key"), item.get("asset_id")) not in present
    ]


def _require_table_access(session: Session, kind: AssetKind, asset_id: uuid.UUID) -> None:
    if kind == AssetKind.DATATABLE and table_held(session, [asset_id]):
        raise ManagedPipelineAccessRefreshing()
