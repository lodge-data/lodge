"""Copy markers: the skipped run record each copied pipeline gets.

A function step finds the table it writes from its own earlier recorded
outputs. The marker gives a copied step that history, so its first run writes
into the copied table. Markers also make a copy detectable, so a retried copy
finishes instead of copying twice. A target with definitions but no markers
was not made by a copy, so the engine refuses it rather than merging into it.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlmodel import Session, col, select

from backend.models.automation import Function, WorkflowAgentTask
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.modeling.lifecycle import ModelAsset
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
)
from backend.models.pipelines.enums import ManagedPipelineRunStatus, ManagedPipelineTriggerType
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.models.transforms.storage import Transform
from backend.models.workspaces.app import AppWorkspace
from backend.modules.managed_pipelines.definitions.state import definition_nodes
from backend.modules.managed_pipelines.runs.records import create_pipeline_run_record
from backend.modules.projects.definition_copy.report import CopyReport, pipeline_uses_customer_ai

#: The run each copied pipeline gets in place of history: it binds function
#: outputs to the copied tables and marks the pipeline as copied.
_COPY_MARKER_SERVICE = "project_definition_copy"
_COPY_MARKER_KEY = "definition_copy"
_COPY_MARKER_REASON = (
    "Copied from a template project. No step ran. This record binds the copied "
    "output tables so the first run writes into them."
)


#: Every kind of definition a copy creates. Each is a table model with ``id`` and
#: ``project_id`` columns; they share no base class that declares them.
_DEFINITION_MODELS: tuple[Any, ...] = (
    EntityTypeDefinition,
    RelationshipTypeDefinition,
    Function,
    WorkflowAgentTask,
    DataTable,
    Transform,
    ModelAsset,
    TabularOntologyMapping,
    ManagedPipelineDefinition,
    OntologyOperationTypeDefinition,
    AppWorkspace,
)


def holds_definitions(session: Session, project_id: uuid.UUID) -> bool:
    """True when the project already has any definition a copy would create."""
    return any(
        session.exec(select(model.id).where(model.project_id == project_id).limit(1)).first()
        is not None
        for model in _DEFINITION_MODELS
    )


def copy_markers(session: Session, project_id: uuid.UUID) -> list[ManagedPipelineRun]:
    return list(
        session.exec(
            select(ManagedPipelineRun)
            .where(ManagedPipelineRun.project_id == project_id)
            .where(ManagedPipelineRun.service_identity == _COPY_MARKER_SERVICE)
            .where(col(ManagedPipelineRun.run_key).endswith(f":{_COPY_MARKER_KEY}"))
        ).all()
    )


def report_from_markers(session: Session, project: Project) -> CopyReport:
    report = CopyReport()
    for marker in copy_markers(session, project.id):
        report.pipeline_ids.append(marker.definition_id)
        nodes = definition_nodes(session, marker.definition_id)
        if pipeline_uses_customer_ai((node.node_type, node.config) for node in nodes):
            report.ai_pipeline_ids.append(marker.definition_id)
    return report


def record_copy_marker(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    actor_id: uuid.UUID | None,
    output_bindings: dict[str, list[dict[str, Any]]],
) -> None:
    """A skipped run whose nodes carry the copied output tables.

    A function step finds the table it writes from its own earlier recorded
    outputs (``function_materialize._owned_output_table_id``). This record gives
    the copied step that history, so its first run writes into the copied
    table and the copied mapping sees those rows. Its status says no step ran.
    """
    now = datetime.now(timezone.utc)
    run = create_pipeline_run_record(
        session,
        definition=definition,
        run_key=f"{definition.id}:{_COPY_MARKER_KEY}",
        trigger_reason=ManagedPipelineTriggerType.MANUAL.value,
        actor_id=actor_id,
        service_identity=_COPY_MARKER_SERVICE,
        input_fingerprints={_COPY_MARKER_KEY: True},
        status=ManagedPipelineRunStatus.SKIPPED.value,
    )
    run.completed_at = now
    session.add(run)
    for node in session.exec(
        select(ManagedPipelineRunNode).where(ManagedPipelineRunNode.run_id == run.id)
    ).all():
        node.status = ManagedPipelineRunStatus.SKIPPED.value
        node.skipped_reason = _COPY_MARKER_REASON
        node.completed_at = now
        node.output_assets = output_bindings.get(node.node_key, [])
        session.add(node)
    session.flush()
