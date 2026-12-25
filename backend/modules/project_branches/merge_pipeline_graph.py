"""Merge a pipeline graph without replacing its delivery and version history."""

from __future__ import annotations

import copy
import uuid
from typing import Any, cast

from sqlalchemy import func
from sqlmodel import Session, select

from backend.core.ontology.branch_scope import main_branch_scope_for_promotion
from backend.core.ontology.branch_visibility import main_owned_clause
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
    ManagedPipelineNode,
    ManagedPipelineTrigger,
)
from backend.modules.managed_pipelines.definitions.state import (
    definition_triggers,
    rows_to_trigger_specs,
    write_version,
)
from backend.modules.managed_pipelines.definitions.triggers import _sync_trigger_rows


def merge_pipeline_graph(
    session: Session,
    *,
    branch_id: uuid.UUID,
    working: ManagedPipelineDefinition,
    main: ManagedPipelineDefinition,
) -> None:
    """Replace graph configuration, retaining stable trigger IDs and old snapshots."""
    with main_branch_scope_for_promotion(session):
        branch_nodes = session.exec(
            select(ManagedPipelineNode)
            .where(ManagedPipelineNode.definition_id == working.id)
            .where(ManagedPipelineNode.project_branch_id == branch_id)
            .execution_options(include_all_project_branches=True)
        ).all()
        branch_triggers = session.exec(
            select(ManagedPipelineTrigger)
            .where(ManagedPipelineTrigger.definition_id == working.id)
            .where(ManagedPipelineTrigger.project_branch_id == branch_id)
            .execution_options(include_all_project_branches=True)
        ).all()
        main_nodes = session.exec(
            select(ManagedPipelineNode)
            .where(ManagedPipelineNode.definition_id == main.id)
            .where(main_owned_clause(ManagedPipelineNode))
            .execution_options(include_all_project_branches=True)
        ).all()
        for row in main_nodes:
            session.delete(row)
        session.flush()
        nodes = []
        for row in branch_nodes:
            values = {
                column.key: copy.deepcopy(getattr(row, column.key))
                for column in cast(Any, ManagedPipelineNode).__table__.columns
                if column.key
                not in {"id", "definition_id", "project_branch_id", "created_at", "updated_at"}
            }
            node = ManagedPipelineNode(**values, definition_id=main.id, project_branch_id=None)
            session.add(node)
            nodes.append(node)
        session.flush()

        # Branch snapshots contain scheduling state from checkout. Do not rewind
        # an unchanged Main trigger's next firing when replaying its config.
        existing = {row.trigger_key: row for row in definition_triggers(session, main.id)}
        unchanged = {
            row.trigger_key: existing[row.trigger_key].next_fire_at
            for row in branch_triggers
            if row.trigger_key in existing
            and row.trigger_type == existing[row.trigger_key].trigger_type
            and row.config == existing[row.trigger_key].config
            and row.enabled == existing[row.trigger_key].enabled
        }
        triggers = _sync_trigger_rows(
            session, definition=main, triggers=rows_to_trigger_specs(branch_triggers)
        )
        for trigger in triggers:
            if trigger.trigger_key in unchanged:
                trigger.next_fire_at = unchanged[trigger.trigger_key]
                session.add(trigger)

        latest = session.exec(
            select(func.max(ManagedPipelineDefinitionVersion.version))
            .where(ManagedPipelineDefinitionVersion.definition_id == main.id)
            .where(main_owned_clause(ManagedPipelineDefinitionVersion))
            .execution_options(include_all_project_branches=True)
        ).one()
        main.active_version = max(main.active_version, working.active_version, latest or 0) + 1
        session.add(main)
        write_version(
            session,
            definition=main,
            nodes=nodes,
            triggers=triggers,
            actor_id=working.updated_by,
            change_reason="branch_merge",
        )
