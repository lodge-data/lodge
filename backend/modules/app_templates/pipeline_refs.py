"""Read and rebind the names an operational rule or a pipeline uses.

A rule names its entity type (which is its operation type's target), the state
its trigger waits for, the property its trigger or condition reads, and the
properties its parameter bindings read. A pipeline's ``ontology_query`` steps
name the queried types, their states and filtered properties, and the
relationship, type and state of a ``linked_to`` probe. Its
``property_writeback`` steps name the written type, the written property and
the property matched on. Every other step and every trigger is opaque content.
"""

from __future__ import annotations

import copy
from typing import Any

from backend.models.pipelines.enums import ManagedPipelineNodeType
from backend.modules.app_templates.walk import Walk, entity_list, without
from backend.modules.managed_pipelines.errors import ManagedPipelineValidationError
from backend.modules.managed_pipelines.ontology_query_filters import (
    parse_query_property_filters,
)

_ONTOLOGY_QUERY = ManagedPipelineNodeType.ONTOLOGY_QUERY.value
_PROPERTY_WRITEBACK = ManagedPipelineNodeType.PROPERTY_WRITEBACK.value
#: Query step keys that hold no ontology name: record kind, action filters, limits.
_QUERY_PLAIN_KEYS = frozenset(
    {
        "record_kind",
        "action_type_id",
        "action_status",
        "created_from",
        "created_before",
        "limit",
    }
)
#: Writeback step keys that name the upstream table's columns, never the ontology.
_WRITEBACK_PLAIN_KEYS = frozenset({"value_field", "match_by", "match_field"})


def walk_rule(payload: dict[str, Any], walk: Walk) -> dict[str, Any]:
    """The rule with its entity type rebound; ``walk`` records what it names."""
    out = copy.deepcopy(payload)
    entity_type = payload["entity_type"]
    out["entity_type"] = walk.entity(entity_type)
    trigger = payload["trigger_config"] or {}
    walk.state(trigger.get("state"), entity_type)
    walk.prop(trigger.get("property"), entity_type)
    walk.prop((payload["condition"] or {}).get("property"), entity_type)
    for binding in (out["parameter_bindings"] or {}).values():
        if isinstance(binding, dict) and "property" in binding:
            walk.prop(binding["property"], entity_type)
        elif isinstance(binding, dict) and "linked" in binding:
            link = binding["linked"]
            walk.prop(link.get("property"), walk.other_end(link["relationship"], entity_type))
            link["relationship"] = walk.relationship(link["relationship"])
        elif not (isinstance(binding, dict) and "record" in binding):
            walk.keep_opaque(binding)
    return out


def walk_pipeline(payload: dict[str, Any], walk: Walk) -> dict[str, Any]:
    """The pipeline with its query and writeback names rebound."""
    out = copy.deepcopy(payload)
    out["nodes"] = [_node(node, walk) for node in payload["nodes"]]
    for trigger in payload["triggers"]:
        walk.keep_opaque(trigger["config"])
    return out


def _node(node: dict[str, Any], walk: Walk) -> dict[str, Any]:
    config = node["config"] or {}
    if node["node_type"] == _ONTOLOGY_QUERY:
        return {**node, "config": _query(config, walk)}
    if node["node_type"] == _PROPERTY_WRITEBACK:
        return {**node, "config": _writeback(config, walk)}
    walk.keep_opaque(config)
    return node


def _query(config: dict[str, Any], walk: Walk) -> dict[str, Any]:
    out = copy.deepcopy(config)
    types, renamed = entity_list(config.get("entity_types"), walk)
    if isinstance(config.get("entity_types"), list):
        out["entity_types"] = renamed
    single = config.get("entity_type")
    if single:
        out["entity_type"] = walk.entity(single)
    # Multi-select wins over the single type at run time.
    queried = types or ([single] if isinstance(single, str) and single else [])
    owner = queried[0] if len(queried) == 1 else None
    object_state = config.get("object_state")
    if isinstance(object_state, dict):
        for state in object_state.get("values") or []:
            walk.state(state, owner)
    _filters(config.get("property_filters"), owner, walk)
    linked = config.get("linked_to")
    if isinstance(linked, dict):
        out["linked_to"] = _linked_to(linked, owner, walk)
    walk.keep_opaque(
        without(
            config,
            {
                *_QUERY_PLAIN_KEYS,
                "entity_types",
                "entity_type",
                "object_state",
                "property_filters",
                "linked_to",
            },
        )
    )
    return out


def _filters(raw: Any, owner: str | None, walk: Walk) -> None:
    """Record the property each ``key:op:value`` condition reads, OR-groups included.

    Filters the pipeline grammar refuses name nothing it can read; they are kept
    whole as opaque content.
    """
    try:
        conditions = parse_query_property_filters(raw)
    except ManagedPipelineValidationError:
        walk.keep_opaque(raw)
        return
    for condition in conditions:
        walk.prop(condition.key, owner)


def _linked_to(linked: dict[str, Any], owner: str | None, walk: Walk) -> dict[str, Any]:
    out = dict(linked)
    relationship = linked.get("relationship_type")
    target_type = linked.get("target_entity_type")
    if relationship:
        out["relationship_type"] = walk.relationship(relationship)
    if target_type:
        out["target_entity_type"] = walk.entity(target_type)
    if isinstance(target_type, str) and target_type:
        far_end: str | None = target_type
    else:
        far_end = walk.other_end(relationship, owner)
    target_state = linked.get("target_object_state")
    if isinstance(target_state, dict):
        for state in target_state.get("values") or []:
            walk.state(state, far_end)
    return out


def _writeback(config: dict[str, Any], walk: Walk) -> dict[str, Any]:
    out = copy.deepcopy(config)
    entity_type = config.get("entity_type")
    if entity_type:
        out["entity_type"] = walk.entity(entity_type)
    walk.prop(config.get("property_name"), entity_type)
    walk.prop(config.get("match_property"), entity_type)
    walk.keep_opaque(
        without(
            config,
            {*_WRITEBACK_PLAIN_KEYS, "entity_type", "property_name", "match_property"},
        )
    )
    return out
