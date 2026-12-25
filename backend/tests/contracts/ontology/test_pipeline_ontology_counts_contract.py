"""Unit coverage for managed-pipeline ontology border dispatch."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from sqlmodel import Session, select

from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.documents.documents import Document
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.models.knowledge.ontology_projection_policies import OntologyProjectionPolicy
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.pipelines.definitions import ManagedPipelineDefinition, ManagedPipelineNode
from backend.models.pipelines.enums import ManagedPipelineNodeType, ManagedPipelineRunStatus
from backend.models.pipelines.runs import ManagedPipelineRun, ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.asset_graph.assets import (
    document_chunks as _document_chunks_asset,  # noqa: F401
)
from backend.modules.asset_graph.assets import (
    entities as _entities_asset,  # noqa: F401
)
from backend.modules.asset_graph.assets import (
    tabular_agent_entities as _tabular_agent_entities_asset,  # noqa: F401
)
from backend.modules.asset_graph.assets.document_chunks import DOCUMENTS_PARTITION_SPEC
from backend.modules.asset_graph.core.dynamic_partitions import has_partition_key
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.freshness import (
    FreshnessStatus,
    _ontology_projection_status,
)
from backend.modules.managed_pipelines.graph.execution import node_from_row
from backend.modules.managed_pipelines.ontology.border import pipeline_border_ontology_dispatches
from backend.modules.ontology.asset_contracts.types import (
    CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
    TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS,
    TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY,
)
from backend.tests.support.pipeline_actors import (
    as_pipeline_worker,
    pipeline_actor_scope,  # noqa: F401 -- fixture
)

pytestmark = [pytest.mark.unit, pytest.mark.usefixtures("pipeline_actor_scope")]

# The ontology border runs inside a pipeline advance, in the system worker scope.
pipeline_border_ontology_dispatches = as_pipeline_worker(pipeline_border_ontology_dispatches)


def test_pipeline_border_queues_row_agent_ontology_for_ready_terminal_table(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    datatable = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Discern Identities",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[{"name": "full_name", "type": "TEXT"}],
        source_filename="discern-identities.csv",
    )
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Identity pipeline {uuid.uuid4().hex}",
        status="active",
    )
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"manual:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=definition.id,
        project_id=project.id,
        node_key="publish_identities",
        node_type="transform_run",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.DATATABLE.value,
                "asset_id": str(datatable.id),
            }
        ],
    )
    definition_node = ManagedPipelineNode(
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        node_key=run_node.node_key,
        node_type=ManagedPipelineNodeType.TRANSFORM_RUN.value,
        display_name="Publish identities",
        enabled=True,
    )
    db_session.add_all([datatable, definition, definition_node, run, run_node])
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DATATABLE.value,
            source_asset_id=datatable.id,
            target_asset_key="tabular_ontology",
            mode="terminal_only",
            metadata_json={
                "ontology_contract_mode": CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
                TABULAR_ENTITY_PROJECTION_MODE_METADATA_KEY: (
                    TABULAR_ENTITY_PROJECTION_MODE_AGENT_ROWS
                ),
                "agent_entity_types": ["person"],
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="person",
            enabled=True,
        )
    )
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"related_to_{uuid.uuid4().hex[:8]}",
            display_name="Related to",
            from_entity_type="*",
            to_entity_type="*",
            cardinality="many_to_many",
            inference_enabled=True,
        )
    )
    db_session.commit()

    dispatches = pipeline_border_ontology_dispatches(
        db_session,
        run,
        [run_node],
        {run_node.node_key: node_from_row(definition_node)},
        now=datetime(2026, 5, 23, tzinfo=timezone.utc),
    )
    db_session.commit()

    assert len(dispatches) == 1
    receipt = dispatches[0]
    assert receipt["role"] == "pipeline_ontology_readiness"
    assert receipt["node_key"] == "publish_identities"
    assert receipt["asset_kind"] == "ontology_projection_run"
    assert receipt["source_asset_id"] == str(datatable.id)
    assert receipt["status"] == "running"
    assert (
        receipt["request_proof"]["ontology_contract"]["mode"]
        == CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS
    )
    assert receipt["request_proof"]["source_transaction_id"] is None
    assert receipt["request_proof"]["row_agent_request_fingerprint"]
    execution = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.id == uuid.UUID(dispatches[0]["asset_graph_execution_id"])
        )
    ).one()
    assert execution.status == AssetGraphExecutionStatus.QUEUED
    assert execution.asset_key == "tabular_agent_entities"
    assert execution.partition_key == str(datatable.id)
    assert execution.source == receipt["queue_owner"]
    assert execution.source.startswith(f"pipeline:{run.id}:")


def test_pipeline_border_registers_generated_document_partition_before_dispatch(
    monkeypatch: pytest.MonkeyPatch,
    db_session: Session,
    project: Project,
) -> None:
    monkeypatch.setattr(
        "backend.modules.ontology.asset_contracts.service.has_active_agent",
        lambda _session: True,
    )
    document = Document(
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Generated weekly audit report.docx",
        source_path="generated/weekly-audit-report.docx",
        mime_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        processing_status="completed",
        original_blob_key=f"documents/{project.id}/{uuid.uuid4()}.bin",
    )
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Document output pipeline {uuid.uuid4().hex}",
        status="active",
    )
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"manual:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        actor_id=project.owner_id,
    )
    run_node = ManagedPipelineRunNode(
        tenant_id=project.tenant_id,
        run_id=run.id,
        definition_id=definition.id,
        project_id=project.id,
        node_key="generate_report",
        node_type=ManagedPipelineNodeType.FUNCTION_RUN.value,
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        output_assets=[
            {
                "asset_kind": AssetKind.DOCUMENT.value,
                "asset_id": str(document.id),
            }
        ],
    )
    definition_node = ManagedPipelineNode(
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        node_key=run_node.node_key,
        node_type=ManagedPipelineNodeType.FUNCTION_RUN.value,
        display_name="Generate report",
        enabled=True,
    )
    db_session.add_all([document, definition, definition_node, run, run_node])
    db_session.add(
        OntologyProjectionPolicy(
            tenant_id=project.tenant_id,
            project_id=project.id,
            source_asset_kind=AssetKind.DOCUMENT.value,
            source_asset_id=document.id,
            target_asset_key="entities",
            mode="terminal_only",
            metadata_json={
                "ontology_contract_mode": CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
                "entity_type_scope": "unbounded",
                "relationship_type_scope": "unbounded",
            },
        )
    )
    db_session.add(
        EntityResolutionContract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type_name="*",
            enabled=True,
        )
    )
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=f"document_related_to_{uuid.uuid4().hex[:8]}",
            display_name="Related to",
            from_entity_type="*",
            to_entity_type="*",
            cardinality="many_to_many",
            inference_enabled=True,
        )
    )
    db_session.commit()

    dispatches = pipeline_border_ontology_dispatches(
        db_session,
        run,
        [run_node],
        {run_node.node_key: node_from_row(definition_node)},
        now=datetime(2026, 6, 9, tzinfo=timezone.utc),
    )
    db_session.commit()

    assert has_partition_key(db_session, DOCUMENTS_PARTITION_SPEC, str(document.id))
    assert dispatches == [
        {
            "node_key": "generate_report",
            "asset_kind": AssetKind.DOCUMENT.value,
            "asset_id": str(document.id),
            "target_asset_key": "entities",
            "partition_key": str(document.id),
            "asset_graph_execution_id": dispatches[0]["asset_graph_execution_id"],
            "contract_mode": CONTRACT_MODE_ENTITIES_AND_RELATIONSHIPS,
        }
    ]
    execution = db_session.exec(
        select(AssetGraphExecution).where(
            AssetGraphExecution.id == uuid.UUID(dispatches[0]["asset_graph_execution_id"])
        )
    ).one()
    assert execution.status == AssetGraphExecutionStatus.QUEUED
    assert execution.asset_key == "entities"
    assert execution.partition_key == str(document.id)
    assert execution.source == "pipeline_border"


def test_ontology_freshness_accepts_asset_id_as_execution_id(
    db_session: Session,
    project: Project,
) -> None:
    execution = AssetGraphExecution(
        tenant_id=project.tenant_id,
        asset_key="tabular_agent_entities",
        partition_key=str(uuid.uuid4()),
        dedupe_key=f"legacy\x1ftabular_agent_entities\x1f{uuid.uuid4()}",
        source="pipeline_border",
        status=AssetGraphExecutionStatus.SUCCEEDED,
        attempts=1,
        max_attempts=3,
        next_attempt_at=datetime(2026, 5, 23, tzinfo=timezone.utc),
        last_finished_at=datetime(2026, 5, 23, tzinfo=timezone.utc),
    )
    definition = ManagedPipelineDefinition(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name=f"Freshness pipeline {uuid.uuid4().hex}",
        status="active",
    )
    run = ManagedPipelineRun(
        tenant_id=project.tenant_id,
        definition_id=definition.id,
        project_id=project.id,
        run_key=f"manual:{uuid.uuid4()}",
        definition_version=1,
        trigger_reason="manual",
        status=ManagedPipelineRunStatus.SUCCEEDED.value,
        completed_at=datetime(2026, 5, 23, tzinfo=timezone.utc),
        output_assets=[
            {
                "asset_kind": "asset_graph_execution",
                "asset_id": str(execution.id),
                "role": "pipeline_border_ontology_dispatch",
                "source_asset_kind": AssetKind.DATATABLE.value,
                "source_asset_id": str(uuid.uuid4()),
                "target_asset_key": "tabular_agent_entities",
                "partition_key": execution.partition_key,
            }
        ],
    )
    db_session.add_all([execution, definition, run])
    db_session.commit()

    status = _ontology_projection_status(db_session, run)

    assert status.status == FreshnessStatus.FRESH
    assert status.reason == "1 ontology dispatch(es) completed."
