"""Shared integration setup for governed observation identity corrections."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.agent.contracts import AgentInvocationContext
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.tables.duckdb import query_datatable
from backend.models.communications.conversations import Conversation
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.observation_identity_correction import OPERATION_KIND


def queued_correction_operation(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID,
    target: Entity,
    datatable_id: uuid.UUID,
    mapping_id: uuid.UUID,
    expected_row_count: int = 1,
    source_refs: list[dict[str, Any]] | None = None,
    monkeypatch: pytest.MonkeyPatch,
) -> tuple[OntologyOperationRun, OntologyOperationExecution]:
    import backend.workers.ontology_operations as worker
    from backend.modules.ontology.operations import observation_identity_correction as adapter

    operation = correction_operation_type(session, project=project, actor_id=actor_id)
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=target,
        parameters=correction_parameters(
            datatable_id,
            mapping_id,
            expected_row_count=expected_row_count,
        ),
        source_refs=(
            source_refs
            if source_refs is not None
            else [{"kind": "datatable", "id": str(datatable_id)}]
        ),
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    monkeypatch.setattr(worker.run_ontology_operation_execution, "send", lambda *_a, **_k: None)
    execute_operation_run(
        session,
        run=run,
        actor_id=actor_id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    execution = session.exec(
        select(OntologyOperationExecution).where(
            col(OntologyOperationExecution.operation_run_id) == run.id
        )
    ).one()
    monkeypatch.setattr(adapter, "report_progress", local_progress_writer(session))
    session.commit()
    return run, execution


def local_progress_writer(session: Session):
    def record_local_progress(
        _kind,
        run_id,
        *,
        done=None,
        stage=None,
        values=None,
        **_kwargs,
    ) -> bool:
        row = session.get(OntologyOperationExecution, run_id)
        assert row is not None
        row.work_units_done = max(row.work_units_done, int(done or 0))
        row.stage = str(stage or row.stage)
        row.checkpoint = dict((values or {}).get("checkpoint") or {})
        session.add(row)
        session.flush()
        return True

    # The fixture owns an outer rollback transaction, so a second connection
    # cannot see the claimed row. The shared progress writer has separate
    # lifecycle contract coverage; adapter tests keep checkpoints local.
    return record_local_progress


def correction_operation_type(
    session: Session,
    *,
    project: Project,
    actor_id: uuid.UUID,
) -> OntologyOperationTypeDefinition:
    return create_operation_type(
        session,
        project=project,
        name=f"correct_observation_{uuid.uuid4().hex[:8]}",
        display_name="Correct observation identity",
        target_entity_type="hive_object",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter=OPERATION_KIND,
        parameter_schema=correction_parameter_schema(),
        actor_id=actor_id,
    )


def correction_parameters(
    datatable_id: uuid.UUID,
    mapping_id: uuid.UUID,
    *,
    expected_row_count: int = 1,
) -> dict[str, Any]:
    return {
        "datatable_id": str(datatable_id),
        "mapping_id": str(mapping_id),
        "source_match": {"observer": "camera-1", "local_id": "track-a-1"},
        "expected_current_identity": {"entity_key": "mug-a"},
        "corrected_identity": {"entity_key": "mug-b"},
        "expected_row_count": expected_row_count,
        "reason": "track-a-1 was visually confirmed as Mug B",
    }


def agent_context(
    conversation: Conversation,
    tool_name: str,
    user_id: uuid.UUID,
) -> AgentInvocationContext:
    return AgentInvocationContext(
        conversation_id=conversation.id,
        model_id="codex-test",
        tool_name=tool_name,
        tool_call_id=f"{tool_name}-{uuid.uuid4()}",
        turn_index=0,
        user_id=user_id,
    )


def correction_parameter_schema() -> dict[str, Any]:
    required = [
        "datatable_id",
        "mapping_id",
        "source_match",
        "expected_current_identity",
        "corrected_identity",
        "expected_row_count",
        "reason",
    ]
    return {
        "type": "object",
        "required": required,
        "properties": {
            "datatable_id": {"type": "string"},
            "mapping_id": {"type": "string"},
            "source_match": {"type": "object"},
            "expected_current_identity": {"type": "object"},
            "corrected_identity": {"type": "object"},
            "expected_row_count": {"type": "integer", "minimum": 1},
            "reason": {"type": "string", "minLength": 1, "maxLength": 2000},
        },
        "additionalProperties": False,
    }


def entity(session: Session, project: Project, name: str) -> Entity:
    return session.exec(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.canonical_name) == name,
            col(Entity.archived_at).is_(None),
        )
    ).one()


def enable_operation_host(session: Session, project: Project) -> None:
    entity_type = session.exec(
        select(EntityTypeDefinition).where(
            col(EntityTypeDefinition.project_id) == project.id,
            col(EntityTypeDefinition.name) == "hive_object",
        )
    ).one()
    entity_type.operational_config = {
        "enabled": True,
        "initial_state": "observed",
        "states": [{"name": "observed", "display_name": "Observed"}],
    }
    session.add(entity_type)
    session.flush()


def identity_for_track(session: Session, table: DataTable) -> str:
    return query_datatable(
        session,
        table,
        "SELECT entity_key FROM dt WHERE local_id = ?",
        params=["track-a-1"],
    ).rows[0]["entity_key"]


def instant(hour: int) -> datetime:
    return datetime(2026, 8, 20, hour, 0, tzinfo=timezone.utc)
