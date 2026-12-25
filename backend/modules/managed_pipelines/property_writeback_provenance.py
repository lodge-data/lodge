"""Per-value provenance for the values a ``property_writeback`` step writes.

Each written value gets the standard ``ontology_property_provenance`` row,
naming the pipeline (``workflow_automation``) with the run and step in its
locator, so "who last set this and why" reads the same as for every other
writer. The step's inputs are the entities its upstream ``ontology_query``
steps read in the same run, with the properties each query returned. Those
are recorded per (run, step) so a later change to any of them reports the
written values stale.
"""

from __future__ import annotations

import uuid
from collections import deque
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass, field
from typing import Any

from sqlmodel import Session

from backend.core.ontology.provenance.properties import record_entity_property_provenance
from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.models.pipelines.runs import ManagedPipelineRunNode
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.node_roles import ONTOLOGY_ENTITIES_ROLE
from backend.modules.managed_pipelines.typed_io.common import UPSTREAM_KEY
from backend.modules.ontology.computed_values.inputs import (
    InputRead,
    logical_pairs,
    merge_wanted,
    read_inputs,
    store_pipeline_inputs,
)
from backend.modules.ontology.projection.contract import (
    complete_projection_run,
    start_projection_run,
)


@dataclass(frozen=True)
class WritebackProducer:
    """The pipeline run and step a writeback belongs to, and what it read."""

    definition_id: uuid.UUID
    run_id: uuid.UUID
    node_key: str
    actor_id: uuid.UUID | None
    inputs: list[InputRead] = field(default_factory=list)


def writeback_producer(
    session: Session,
    *,
    definition_node: ExecutionNode,
    run_node: ManagedPipelineRunNode,
    run_nodes: Mapping[str, ManagedPipelineRunNode],
    ordered_nodes: list[ExecutionNode],
    actor_id: uuid.UUID | None,
) -> WritebackProducer:
    """The producer of a writeback step, with its inputs read now, before it writes."""

    return WritebackProducer(
        definition_id=run_node.definition_id,
        run_id=run_node.run_id,
        node_key=definition_node.node_key,
        actor_id=actor_id,
        inputs=read_inputs(
            session, upstream_ontology_reads(definition_node, ordered_nodes, run_nodes)
        ),
    )


def upstream_ontology_reads(
    definition_node: ExecutionNode,
    ordered_nodes: list[ExecutionNode],
    run_nodes: Mapping[str, ManagedPipelineRunNode],
) -> dict[uuid.UUID, set[str] | None]:
    """Entity id -> property names, for every entity an ancestor ontology query returned."""

    by_key = {node.node_key: node for node in ordered_nodes}
    wanted: dict[uuid.UUID, set[str] | None] = {}
    seen: set[str] = set()
    queue = deque(_upstream_keys(definition_node))
    while queue:
        key = queue.popleft()
        if key in seen:
            continue
        seen.add(key)
        node = by_key.get(key)
        if node is None:
            continue
        queue.extend(_upstream_keys(node))
        run_node = run_nodes.get(key)
        if node.node_type != ManagedPipelineNodeType.ONTOLOGY_QUERY.value or run_node is None:
            continue
        for asset in run_node.output_assets or []:
            if not isinstance(asset, dict) or asset.get("role") != ONTOLOGY_ENTITIES_ROLE:
                continue
            for row in asset.get("rows") or ():
                entity_id = _uuid_or_none(row.get("entity_id") if isinstance(row, dict) else None)
                if entity_id is None:
                    continue
                properties = row.get("properties")
                merge_wanted(wanted, entity_id, properties if isinstance(properties, dict) else ())
    return wanted


def record_writeback_provenance(
    session: Session,
    *,
    project: Project,
    producer: WritebackProducer,
    property_name: str,
    written: Mapping[uuid.UUID, Any],
    unchanged: AbstractSet[uuid.UUID] = frozenset(),
) -> None:
    """Record provenance for every value written and the step's inputs.

    ``written`` maps the entity row holding each value to the value now
    stored: the row the step wrote (its branch working copy on a branch), or,
    for a value already held, the row holding it, which on a branch with no
    working copy for that entity is Main's row. ``unchanged`` names the rows
    whose value the step confirmed rather than changed: their entity profile
    describes the same value, so it is not marked stale.
    """

    if not written:
        return
    source_locator = {
        "surface": "run",
        "run_id": str(producer.run_id),
        "node_key": producer.node_key,
    }
    projection_run, envelope = start_projection_run(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        source_asset_kind=AssetKind.WORKFLOW_AUTOMATION,
        source_asset_id=producer.definition_id,
        source_locator=source_locator,
        trigger_kind="managed_pipeline",
        projector_id=f"property_writeback:{producer.node_key}",
        write_scope=f"managed_pipeline_run:{producer.run_id}:{producer.node_key}",
        actor_id=producer.actor_id,
        metadata={"pipeline_run_id": str(producer.run_id), "node_key": producer.node_key},
    )
    emitter = {
        "kind": "managed_pipeline_run",
        "id": str(producer.run_id),
        "node_key": producer.node_key,
        "actor_id": str(producer.actor_id) if producer.actor_id else None,
    }
    for entity_id, value in written.items():
        record_entity_property_provenance(
            session,
            project_id=project.id,
            entity_id=entity_id,
            property_name=property_name,
            value=value,
            source_kind=AssetKind.WORKFLOW_AUTOMATION,
            source_id=producer.definition_id,
            tenant_id=project.tenant_id,
            source_locator=source_locator,
            emitter=emitter,
            projection_envelope=envelope,
            invalidate_profile=entity_id not in unchanged,
        )
    complete_projection_run(
        session,
        projection_run,
        metadata={"pipeline_run_id": str(producer.run_id), "values_written": len(written)},
    )
    store_pipeline_inputs(
        session,
        tenant_id=project.tenant_id,
        pipeline_run_id=producer.run_id,
        node_key=producer.node_key,
        inputs=producer.inputs,
        produced=logical_pairs(session, ((entity_id, property_name) for entity_id in written)),
    )


def _upstream_keys(node: ExecutionNode) -> list[str]:
    configured = node.config.get(UPSTREAM_KEY)
    if configured:
        return [str(configured)]
    return [str(dep["node_key"]) for dep in node.dependencies or [] if dep.get("node_key")]


def _uuid_or_none(value: Any) -> uuid.UUID | None:
    try:
        return uuid.UUID(str(value)) if value else None
    except ValueError:
        return None


__all__ = [
    "WritebackProducer",
    "record_writeback_provenance",
    "upstream_ontology_reads",
    "writeback_producer",
]
