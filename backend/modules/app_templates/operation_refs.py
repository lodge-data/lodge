"""Read and rebind the names an operation type uses.

Structurally read: the target type, its source and resulting states, the
review policy's revision state and required or blocked target properties,
every graph effect (entity and relationship types, entity refs such as
``linked:<relationship>``, states, property maps and ``target_property``
bindings, related-item links) and a ``resource_task`` adapter's roles and
target states. Everything else an operation carries that may name a type
(the parameter schema, the rest of the approval policy, any other adapter's
configuration) is opaque content.
"""

from __future__ import annotations

import copy
from collections.abc import Callable
from typing import Any

from backend.modules.app_templates.walk import Walk, entity_list, without
from backend.modules.ontology.operations.policy import (
    BLOCKED_TARGET_PROPERTIES_POLICY_KEY,
    DECISION_REQUEST_REVISION,
    REQUIRED_TARGET_PROPERTIES_POLICY_KEY,
    REVIEW_DECISIONS_POLICY_KEY,
    REVISION_STATE_POLICY_KEY,
    declared_revision_state_from_policy,
)

_RESOURCE_TASK_STATES = (
    "target_executing_state",
    "target_succeeded_state",
    "target_failed_state",
    "target_cancelled_state",
)
_REF_PREFIXES = ("linked:", "linked_all:")
_TARGET_PROPERTY_ENTITY = "target_property_entity:"


def walk_operation(payload: dict[str, Any], walk: Walk) -> dict[str, Any]:
    """The operation with socket names rebound; ``walk`` records what it names."""
    out = copy.deepcopy(payload)
    target = payload["target_entity_type"]
    out["target_entity_type"] = walk.entity(target)
    for state in payload["allowed_source_states"] or []:
        walk.state(state, target)
    walk.state(payload["resulting_state"], target)
    _approval_policy(payload["approval_policy"] or {}, target, walk)
    walk.keep_opaque(payload["parameter_schema"])
    effect_schema = payload["effect_schema"] or {}
    walk.keep_opaque(without(effect_schema, {"effects"}))
    effects = effect_schema.get("effects") or []
    created: dict[str, str] = {}
    out_effects = [
        _effect(effect, target, created, walk) if isinstance(effect, dict) else effect
        for effect in effects
    ]
    if effects:
        out["effect_schema"] = {**out["effect_schema"], "effects": out_effects}
    if payload["execution_adapter"] == "resource_task":
        out["adapter_config"] = _resource_task(payload["adapter_config"] or {}, target, walk)
    else:
        walk.keep_opaque(payload["adapter_config"])
    return out


def _approval_policy(policy: dict[str, Any], target: str, walk: Walk) -> None:
    decisions = policy.get(REVIEW_DECISIONS_POLICY_KEY)
    if isinstance(decisions, list) and DECISION_REQUEST_REVISION in decisions:
        walk.state(declared_revision_state_from_policy(policy), target)
    for key in (REQUIRED_TARGET_PROPERTIES_POLICY_KEY, BLOCKED_TARGET_PROPERTIES_POLICY_KEY):
        for name in policy.get(key) or []:
            walk.prop(name, target)
    walk.keep_opaque(
        without(
            policy,
            {
                REVIEW_DECISIONS_POLICY_KEY,
                REVISION_STATE_POLICY_KEY,
                REQUIRED_TARGET_PROPERTIES_POLICY_KEY,
                BLOCKED_TARGET_PROPERTIES_POLICY_KEY,
            },
        )
    )


def ref_owner(ref: Any, target: str, created: dict[str, str], walk: Walk) -> str | None:
    """The template type an entity ref points at, when the definition fixes it."""
    text = str(ref or "target")
    if text == "target":
        return target
    if text.startswith("created:"):
        return created.get(text.split(":", 1)[1])
    for prefix in _REF_PREFIXES:
        if text.startswith(prefix):
            return walk.other_end(text[len(prefix) :], target)
    return None


def rename_ref(ref: Any, target: str, walk: Walk) -> Any:
    """Rebind the relationship a ``linked:`` ref follows; record a property-held ref."""
    if not isinstance(ref, str):
        return ref
    for prefix in _REF_PREFIXES:
        if ref.startswith(prefix):
            return prefix + str(walk.relationship(ref[len(prefix) :]))
    if ref.startswith(_TARGET_PROPERTY_ENTITY):
        walk.prop(ref[len(_TARGET_PROPERTY_ENTITY) :], target)
    return ref


def _property_map(mapping: Any, record: Callable[[Any], None], target: str, walk: Walk) -> None:
    """Record each mapped property name with ``record``, and each selector's target property."""
    if not isinstance(mapping, dict):
        return
    for name, selector in mapping.items():
        record(name)
        _selector(selector, target, walk)


def _on_entity(walk: Walk, owner: Any) -> Callable[[Any], None]:
    return lambda name: walk.prop(name, owner)


def _on_relationship(walk: Walk, relationship: Any) -> Callable[[Any], None]:
    return lambda name: walk.relationship_prop(name, relationship)


def _selector(selector: Any, target: str, walk: Walk) -> None:
    if isinstance(selector, dict) and isinstance(selector.get("target_property"), str):
        walk.prop(selector["target_property"], target)


def _state_value(state: Any, owner: str | None, target: str, walk: Walk) -> None:
    if isinstance(state, str):
        walk.state(state, owner)
    elif isinstance(state, dict):
        if "value" in state:
            walk.state(state["value"], owner)
        _selector(state, target, walk)


def _effect(effect: dict[str, Any], target: str, created: dict[str, str], walk: Walk) -> dict:
    out = copy.deepcopy(effect)
    kind = effect.get("kind")
    if kind == "update_target_properties":
        _property_map(effect.get("properties"), _on_entity(walk, target), target, walk)
    elif kind == "adjust_target_numeric_properties":
        _property_map(effect.get("adjustments"), _on_entity(walk, target), target, walk)
    elif kind == "swap_entity_properties":
        owner = ref_owner(effect.get("entity_ref"), target, created, walk)
        out["entity_ref"] = rename_ref(effect.get("entity_ref"), target, walk)
        for name in effect.get("properties") or []:
            walk.prop(name, owner)
    elif kind == "create_entity":
        entity_type = effect.get("entity_type")
        out["entity_type"] = walk.entity(entity_type)
        if effect.get("ref") and isinstance(entity_type, str):
            created[str(effect["ref"])] = entity_type
        _property_map(effect.get("properties"), _on_entity(walk, entity_type), target, walk)
        _state_value(effect.get("state"), entity_type, target, walk)
        _selector(effect.get("canonical_name"), target, walk)
    elif kind in {"update_entity", "update_entity_state"}:
        owner = ref_owner(effect.get("entity_ref"), target, created, walk)
        if "entity_ref" in effect:
            out["entity_ref"] = rename_ref(effect["entity_ref"], target, walk)
        _exclude_refs(effect, out, target, walk)
        _state_value(effect.get("state"), owner, target, walk)
        _property_map(effect.get("properties"), _on_entity(walk, owner), target, walk)
    elif kind in {"create_relationship", "update_relationship", "delete_relationship"}:
        relationship = effect.get("relationship_type")
        if relationship:
            out["relationship_type"] = walk.relationship(relationship)
        for key in ("from_ref", "to_ref"):
            if key in effect:
                out[key] = rename_ref(effect[key], target, walk)
        _exclude_refs(effect, out, target, walk)
        _property_map(effect.get("properties"), _on_relationship(walk, relationship), target, walk)
    elif kind == "upsert_related_entities":
        _related_entities(effect, out, target, walk)
    else:
        walk.keep_opaque(effect)
    return out


def _exclude_refs(effect: dict[str, Any], out: dict[str, Any], target: str, walk: Walk) -> None:
    refs = effect.get("exclude_refs")
    if isinstance(refs, list):
        out["exclude_refs"] = [rename_ref(ref, target, walk) for ref in refs]


def _related_entities(effect: dict[str, Any], out: dict[str, Any], target: str, walk: Walk) -> None:
    entity_type = effect.get("entity_type")
    relationship = effect.get("relationship_type")
    out["entity_type"] = walk.entity(entity_type)
    _state_value(effect.get("state"), entity_type, target, walk)
    out["relationship_type"] = walk.relationship(relationship)
    walk.prop(effect.get("identity_property"), entity_type)
    _property_map(effect.get("properties"), _on_entity(walk, entity_type), target, walk)
    _property_map(
        effect.get("relationship_properties"), _on_relationship(walk, relationship), target, walk
    )
    links = effect.get("item_links")
    if not isinstance(links, list):
        return
    out_links = []
    for link in links:
        if not isinstance(link, dict):
            out_links.append(link)
            continue
        linked_type = link.get("entity_type")
        link_relationship = link.get("relationship_type")
        out_links.append(
            {
                **link,
                "entity_type": walk.entity(linked_type),
                "relationship_type": walk.relationship(link_relationship),
            }
        )
        walk.prop(link.get("match_property"), linked_type)
        _property_map(
            link.get("relationship_properties"),
            _on_relationship(walk, link_relationship),
            target,
            walk,
        )
    out["item_links"] = out_links


def _resource_task(config: dict[str, Any], target: str, walk: Walk) -> dict[str, Any]:
    out = copy.deepcopy(config)
    for key in _RESOURCE_TASK_STATES:
        walk.state(config.get(key), target)
    roles = config.get("roles")
    if isinstance(roles, list):
        out["roles"] = [_role(role, target, walk) for role in roles]
    walk.keep_opaque(without(config, {*_RESOURCE_TASK_STATES, "roles"}))
    return out


def _role(role: Any, target: str, walk: Walk) -> Any:
    if not isinstance(role, dict):
        walk.keep_opaque(role)
        return role
    out = copy.deepcopy(role)
    selector = role.get("selector")
    types: list[str] = []
    if isinstance(selector, dict):
        types, renamed = entity_list(selector.get("entity_types") or [], walk)
        out["selector"] = {**selector, "entity_types": renamed}
        for name in types:
            walk.prop(selector.get("capability_property"), name)
        walk.keep_opaque(without(selector, {"entity_types", "capability_property"}))
    owner = types[0] if len(types) == 1 else None
    for state in role.get("required_states") or []:
        walk.state(state, owner)
    for key in ("entity_refs", "alternative_entity_refs"):
        if isinstance(role.get(key), list):
            out[key] = [rename_ref(ref, target, walk) for ref in role[key]]
    walk.keep_opaque(
        without(role, {"selector", "required_states", "entity_refs", "alternative_entity_refs"})
    )
    return out
