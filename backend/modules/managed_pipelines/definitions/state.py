"""Managed-pipeline definition rows, specs, and version snapshots."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Iterable, Sequence
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineDefinitionVersion,
    ManagedPipelineDependencySpec,
    ManagedPipelineNode,
    ManagedPipelineNodeSpec,
    ManagedPipelineTrigger,
    ManagedPipelineTriggerSpec,
)


def definition_nodes(session: Session, definition_id: uuid.UUID) -> list[ManagedPipelineNode]:
    return list(
        session.exec(
            select(ManagedPipelineNode)
            .where(ManagedPipelineNode.definition_id == definition_id)
            .order_by(col(ManagedPipelineNode.node_key))
        ).all()
    )


def definition_triggers(
    session: Session,
    definition_id: uuid.UUID,
) -> list[ManagedPipelineTrigger]:
    return list(
        session.exec(
            select(ManagedPipelineTrigger)
            .where(ManagedPipelineTrigger.definition_id == definition_id)
            .order_by(col(ManagedPipelineTrigger.trigger_key))
        ).all()
    )


def rows_to_node_specs(rows: Iterable[ManagedPipelineNode]) -> list[ManagedPipelineNodeSpec]:
    return [
        ManagedPipelineNodeSpec(
            node_key=row.node_key,
            node_type=row.node_type,
            display_name=row.display_name,
            config=row.config,
            dependencies=[
                ManagedPipelineDependencySpec.model_validate(dep) for dep in row.dependencies
            ],
            position=row.position,
            enabled=row.enabled,
        )
        for row in rows
    ]


def rows_to_trigger_specs(
    rows: Iterable[ManagedPipelineTrigger],
) -> list[ManagedPipelineTriggerSpec]:
    return [
        ManagedPipelineTriggerSpec(
            trigger_key=row.trigger_key,
            trigger_type=row.trigger_type,
            display_name=row.display_name,
            config=row.config,
            enabled=row.enabled,
            next_fire_at=row.next_fire_at,
        )
        for row in rows
    ]


def definition_to_parts(
    session: Session,
    definition: ManagedPipelineDefinition,
) -> tuple[list[ManagedPipelineNode], list[ManagedPipelineTrigger]]:
    return definition_nodes(session, definition.id), definition_triggers(session, definition.id)


def graph_fingerprint(snapshot: dict[str, Any]) -> str:
    return hashlib.sha256(_canonical_json(snapshot).encode("utf-8")).hexdigest()


def write_version(
    session: Session,
    *,
    definition: ManagedPipelineDefinition,
    nodes: Sequence[ManagedPipelineNode],
    triggers: Sequence[ManagedPipelineTrigger],
    actor_id: Optional[uuid.UUID],
    change_reason: str,
) -> ManagedPipelineDefinitionVersion:
    snapshot = _definition_snapshot(definition, nodes, triggers)
    row = ManagedPipelineDefinitionVersion(
        tenant_id=definition.tenant_id,
        definition_id=definition.id,
        project_id=definition.project_id,
        version=definition.active_version,
        graph_fingerprint=graph_fingerprint(snapshot),
        snapshot=snapshot,
        created_by=actor_id,
        change_reason=change_reason,
    )
    session.add(row)
    session.flush()
    return row


def _canonical_json(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), default=str)


def _node_snapshot(row: ManagedPipelineNode) -> dict[str, Any]:
    return {
        "node_id": str(row.id),
        "definition_id": str(row.definition_id),
        "node_key": row.node_key,
        "node_type": row.node_type,
        "display_name": row.display_name,
        "config": row.config,
        "dependencies": row.dependencies,
        "position": row.position,
        "enabled": row.enabled,
    }


def _trigger_snapshot(row: ManagedPipelineTrigger) -> dict[str, Any]:
    return {
        "trigger_key": row.trigger_key,
        "trigger_type": row.trigger_type,
        "display_name": row.display_name,
        "config": row.config,
        "enabled": row.enabled,
        "next_fire_at": row.next_fire_at.isoformat() if row.next_fire_at else None,
    }


def _definition_snapshot(
    definition: ManagedPipelineDefinition,
    nodes: Sequence[ManagedPipelineNode],
    triggers: Sequence[ManagedPipelineTrigger],
) -> dict[str, Any]:
    return {
        "definition_id": str(definition.id),
        "tenant_id": str(definition.tenant_id) if definition.tenant_id else None,
        "project_id": str(definition.project_id),
        "name": definition.name,
        "description": definition.description,
        "triggers_enabled": definition.triggers_enabled,
        "workspace_kind": definition.workspace_kind,
        "owner_id": str(definition.owner_id) if definition.owner_id else None,
        "retry_policy": definition.retry_policy,
        "freshness_policy": definition.freshness_policy,
        "test_scenarios": definition.test_scenarios,
        "nodes": sorted(
            (_node_snapshot(node) for node in nodes), key=lambda item: item["node_key"]
        ),
        "triggers": sorted(
            (_trigger_snapshot(trigger) for trigger in triggers),
            key=lambda item: item["trigger_key"],
        ),
    }


__all__ = [
    "definition_nodes",
    "definition_to_parts",
    "definition_triggers",
    "graph_fingerprint",
    "rows_to_node_specs",
    "rows_to_trigger_specs",
    "write_version",
]
