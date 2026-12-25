"""Assemble the read-only operational model view for a project.

Given a project's entity type definitions, active operation type definitions,
and relationship type definitions, this derives the nodes and edges rendered by
the Operations workspace:

- operational object nodes: ``stratum='operational'`` entity types;
- referenced world nodes: non-operational entity types an action reaches;
- action nodes: operation type definitions attached to their target object;
- edges: action -> object and action -> affected object/world type.

No database access happens here. The API and agent tools fetch rows through the
existing ontology services and pass them in, so the derivation stays unit
testable.
"""

from __future__ import annotations

from typing import Any, Optional

from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.modules.ontology.operations.effect_shapes import related_item_links
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import state_pills_from_config

_RELATIONSHIP_KINDS = {
    "create_relationship",
    "update_relationship",
    "delete_relationship",
}

_RELATED_ENTITY_COLLECTION_KIND = "upsert_related_entities"


def _state_names(config: dict[str, Any] | None) -> set[str]:
    return {str(pill["name"]) for pill in state_pills_from_config(config)}


def far_type_of_relationship(
    from_type: str,
    to_type: str,
    near_type: str,
) -> Optional[str]:
    """Return the entity type on the other end of a relationship."""
    if from_type == near_type and to_type != ENTITY_TYPE_WILDCARD:
        return to_type
    if to_type == near_type and from_type != ENTITY_TYPE_WILDCARD:
        return from_type
    return None


def _unique_type_for_state(
    types_by_state: dict[str, list[str]],
    state: Optional[str],
) -> Optional[str]:
    if not state:
        return None
    types = types_by_state.get(state) or []
    return types[0] if len(types) == 1 else None


def resolve_ref_type(
    ref: str,
    *,
    action_target: str,
    created_types: dict[str, str],
    rels_by_name: dict[str, tuple[str, str]],
    types_by_state: dict[str, list[str]],
    state: Optional[str],
) -> Optional[str]:
    """Resolve an effect entity ref to the entity type it names."""
    ref = ref or "target"
    if ref == "target":
        return action_target
    prefix, _, rest = ref.partition(":")
    if prefix == "created":
        return created_types.get(rest)
    if prefix == "param":
        return None
    if prefix in ("linked", "linked_all"):
        rel = rels_by_name.get(rest)
        if rel is None:
            return None
        return far_type_of_relationship(rel[0], rel[1], action_target)
    if prefix == "target_property_entity":
        return _unique_type_for_state(types_by_state, state)
    return None


def _resolved_target(
    type_name: Optional[str],
    ref: str,
    type_stratum: dict[str, str],
) -> dict[str, Any]:
    stratum = type_stratum.get(type_name) if type_name else None
    return {
        "ref": ref,
        "entity_type": type_name,
        "stratum": stratum,
        "is_operational": stratum == STRATUM_OPERATIONAL,
    }


def normalize_effect(
    effect: dict[str, Any],
    *,
    action_target: str,
    created_types: dict[str, str],
    rels_by_name: dict[str, tuple[str, str]],
    types_by_state: dict[str, list[str]],
    type_stratum: dict[str, str],
) -> dict[str, Any]:
    """Resolve one raw effect dict to a normalized graph effect."""
    verb = str(effect.get("kind") or "")
    raw_state = effect.get("state")
    # A bound state is chosen at run time, so the model can only name a literal.
    state = raw_state if isinstance(raw_state, str) and raw_state else None
    raw_rel = effect.get("relationship_type")
    relationship_type = str(raw_rel) if raw_rel else None

    if verb == "create_entity":
        entity_type = str(effect.get("entity_type") or "") or None
        created_ref = str(effect.get("ref") or "")
        if entity_type and created_ref:
            created_types[created_ref] = entity_type
        ref = f"created:{created_ref}" if created_ref else "created"
        return {
            "verb": verb,
            "ref": ref,
            "target": _resolved_target(entity_type, ref, type_stratum),
            "state": None,
            "relationship_type": None,
            "from_target": None,
            "to_target": None,
        }

    if verb == _RELATED_ENTITY_COLLECTION_KIND:
        entity_type = str(effect.get("entity_type") or "") or None
        direction = str(effect.get("direction") or "related_to_target")
        related_ref = f"parameter:{str(effect.get('parameter') or 'items')}"
        related_target = _resolved_target(entity_type, related_ref, type_stratum)
        target = _resolved_target(action_target, "target", type_stratum)
        from_target, to_target = (
            (related_target, target)
            if direction == "related_to_target"
            else (target, related_target)
        )
        return {
            "verb": verb,
            "ref": related_ref,
            "target": related_target,
            "state": None,
            "relationship_type": relationship_type,
            "from_target": from_target,
            "to_target": to_target,
        }

    if verb in _RELATIONSHIP_KINDS:
        from_ref = str(effect.get("from_ref") or "target")
        to_ref = str(effect.get("to_ref") or "target")
        from_type = resolve_ref_type(
            from_ref,
            action_target=action_target,
            created_types=created_types,
            rels_by_name=rels_by_name,
            types_by_state=types_by_state,
            state=None,
        )
        to_type = resolve_ref_type(
            to_ref,
            action_target=action_target,
            created_types=created_types,
            rels_by_name=rels_by_name,
            types_by_state=types_by_state,
            state=None,
        )
        from_target = _resolved_target(from_type, from_ref, type_stratum)
        to_target = _resolved_target(to_type, to_ref, type_stratum)
        primary = to_target if to_type and to_type != action_target else from_target
        return {
            "verb": verb,
            "ref": to_ref,
            "target": primary,
            "state": None,
            "relationship_type": relationship_type,
            "from_target": from_target,
            "to_target": to_target,
        }

    if verb == "update_target_properties":
        ref = "target"
    else:
        ref = str(effect.get("entity_ref") or "target")
    type_name = resolve_ref_type(
        ref,
        action_target=action_target,
        created_types=created_types,
        rels_by_name=rels_by_name,
        types_by_state=types_by_state,
        state=state,
    )
    return {
        "verb": verb,
        "ref": ref,
        "target": _resolved_target(type_name, ref, type_stratum),
        "state": state,
        "relationship_type": None,
        "from_target": None,
        "to_target": None,
    }


def _item_link_effects(
    raw: dict[str, Any],
    normalized: dict[str, Any],
    type_stratum: dict[str, str],
) -> list[dict[str, Any]]:
    """One normalized link effect per ``item_links`` entry of a related-entity collection."""
    if normalized["verb"] != _RELATED_ENTITY_COLLECTION_KIND:
        return []
    try:
        links = related_item_links(raw)
    except OperationValidationError:
        # A stored definition that fails validation is refused at run time,
        # so the model draws no item links for it.
        return []
    out: list[dict[str, Any]] = []
    for link in links:
        ref = f"item_field:{link.item_field}"
        linked_target = _resolved_target(link.entity_type, ref, type_stratum)
        from_target, to_target = link.oriented(normalized["target"], linked_target)
        out.append(
            {
                "verb": _RELATED_ENTITY_COLLECTION_KIND,
                "ref": ref,
                "target": linked_target,
                "state": None,
                "relationship_type": link.relationship_type,
                "from_target": from_target,
                "to_target": to_target,
            }
        )
    return out


def touched_types(
    effect: dict[str, Any],
) -> list[tuple[Optional[str], Optional[str], Optional[str]]]:
    """Return ``(entity_type, state, relationship_type)`` triples an effect mutates."""
    if effect["verb"] in _RELATIONSHIP_KINDS | {_RELATED_ENTITY_COLLECTION_KIND}:
        out: list[tuple[Optional[str], Optional[str], Optional[str]]] = []
        for side in ("from_target", "to_target"):
            target = effect.get(side)
            if target and target.get("entity_type"):
                out.append((target["entity_type"], None, effect.get("relationship_type")))
        return out
    target = effect.get("target") or {}
    return [(target.get("entity_type"), effect.get("state"), None)]


def _node_id(type_name: str, operational_names: set[str]) -> str:
    return f"object:{type_name}" if type_name in operational_names else f"world:{type_name}"


def _verb_label(verbs: set[str]) -> str:
    if "create_entity" in verbs:
        return "creates"
    if verbs & (_RELATIONSHIP_KINDS | {_RELATED_ENTITY_COLLECTION_KIND}):
        return "links"
    if "update_entity_state" in verbs:
        return "changes state"
    return "updates"


def derive_action_edges(
    action_name: str,
    action_target: str,
    normalized_effects: list[dict[str, Any]],
    *,
    operational_names: set[str],
    known_names: set[str],
) -> list[dict[str, Any]]:
    """Derive the ``operates_on`` and ``mutates`` edges for one action."""
    edges: list[dict[str, Any]] = [
        {
            "id": f"operates_on:{action_name}",
            "kind": "operates_on",
            "source": f"action:{action_name}",
            "target": _node_id(action_target, operational_names),
            "verbs": [],
            "states": [],
            "relationship_types": [],
            "label": "",
        }
    ]

    grouped: dict[str, dict[str, set[str]]] = {}
    for effect in normalized_effects:
        for type_name, state, rel_type in touched_types(effect):
            if not type_name or type_name == action_target or type_name not in known_names:
                continue
            bucket = grouped.setdefault(type_name, {"verbs": set(), "states": set(), "rels": set()})
            bucket["verbs"].add(effect["verb"])
            if state:
                bucket["states"].add(state)
            if rel_type:
                bucket["rels"].add(rel_type)

    for type_name in sorted(grouped):
        bucket = grouped[type_name]
        states = sorted(bucket["states"])
        label = "changes state" if states else _verb_label(bucket["verbs"])
        edges.append(
            {
                "id": f"mutates:{action_name}:{type_name}",
                "kind": "mutates",
                "source": f"action:{action_name}",
                "target": _node_id(type_name, operational_names),
                "verbs": sorted(bucket["verbs"]),
                "states": states,
                "relationship_types": sorted(bucket["rels"]),
                "label": label,
            }
        )
    return edges


def build_operational_model(
    entity_types: list[EntityTypeDefinition],
    operation_types: list[OntologyOperationTypeDefinition],
    relationship_types: list[RelationshipTypeDefinition],
) -> dict[str, Any]:
    """Assemble the full operational-model payload from project rows."""
    type_stratum = {t.name: t.stratum for t in entity_types}
    configs = {t.name: (t.operational_config or {}) for t in entity_types}
    display_by_name = {t.name: t.display_name for t in entity_types}
    icon_by_name = {t.name: t.icon for t in entity_types}
    known_names = set(type_stratum)
    operational_names = {t.name for t in entity_types if t.stratum == STRATUM_OPERATIONAL}
    rels_by_name = {r.name: (r.from_entity_type, r.to_entity_type) for r in relationship_types}

    types_by_state: dict[str, list[str]] = {}
    for name, config in configs.items():
        for state_name in _state_names(config):
            types_by_state.setdefault(state_name, []).append(name)

    objects = [
        {
            "name": t.name,
            "display_name": t.display_name,
            "icon": t.icon,
            "stratum": t.stratum,
            "enabled": bool(configs[t.name].get("enabled")),
            "states": state_pills_from_config(configs[t.name]),
        }
        for t in sorted(
            (t for t in entity_types if t.stratum == STRATUM_OPERATIONAL),
            key=lambda x: x.display_name,
        )
    ]

    referenced_world: dict[str, dict[str, Any]] = {}

    def note_world(type_name: Optional[str]) -> None:
        if not type_name or type_name in operational_names or type_name in referenced_world:
            return
        if type_name not in known_names:
            return
        referenced_world[type_name] = {
            "name": type_name,
            "display_name": display_by_name.get(type_name, type_name),
            "icon": icon_by_name.get(type_name),
            "stratum": type_stratum[type_name],
            "states": state_pills_from_config(configs.get(type_name, {})),
        }

    actions: list[dict[str, Any]] = []
    edges: list[dict[str, Any]] = []

    for op in sorted(operation_types, key=lambda x: x.display_name):
        # Any known type: an operational target moves through states, a world
        # target (a vendor, a part) runs stateless actions.
        if op.target_entity_type not in known_names:
            continue
        raw_schema = op.effect_schema if isinstance(op.effect_schema, dict) else {}
        raw_effects = raw_schema.get("effects")
        raw_effects = raw_effects if isinstance(raw_effects, list) else []
        created_types: dict[str, str] = {}
        norm_effects: list[dict[str, Any]] = []
        for raw in raw_effects:
            if not isinstance(raw, dict):
                continue
            normalized = normalize_effect(
                raw,
                action_target=op.target_entity_type,
                created_types=created_types,
                rels_by_name=rels_by_name,
                types_by_state=types_by_state,
                type_stratum=type_stratum,
            )
            norm_effects.append(normalized)
            norm_effects.extend(_item_link_effects(raw, normalized, type_stratum))

        policy = op.approval_policy or {}
        actions.append(
            {
                "id": op.id,
                "name": op.name,
                "display_name": op.display_name,
                "description": op.description,
                "target_entity_type": op.target_entity_type,
                "parameter_schema": op.parameter_schema or {},
                "allowed_source_states": list(op.allowed_source_states or []),
                "resulting_state": op.resulting_state,
                "approval_policy": policy,
                "side_effect_kind": op.side_effect_kind,
                "execution_adapter": op.execution_adapter,
                "adapter_config": op.adapter_config or {},
                "effect_schema": raw_schema,
                "status": op.status,
                "requires_approval": policy.get("requires_approval", True) is not False,
                "approver_roles": list(policy.get("approver_roles") or []),
                "allow_self_approval": policy.get("allow_self_approval") is not False,
                "review_agent_output": policy.get("review_agent_output") is True,
                "effects": norm_effects,
            }
        )

        note_world(op.target_entity_type)
        for effect in norm_effects:
            for type_name, _, _ in touched_types(effect):
                note_world(type_name)
        edges.extend(
            derive_action_edges(
                op.name,
                op.target_entity_type,
                norm_effects,
                operational_names=operational_names,
                known_names=known_names,
            )
        )

    return {
        "objects": objects,
        "world_types": sorted(referenced_world.values(), key=lambda w: w["display_name"]),
        "actions": actions,
        "edges": edges,
    }


def load_operational_model(session: Any, project: Any) -> dict[str, Any]:
    """Read the three definition tables and build the derived model.

    Owned here rather than at each call site because the list of what feeds
    the model is exactly the thing that drifts: the API route and the agent's
    ``model`` action are meant to answer the same question, and an argument
    added to one of these services in only one of the two places would make
    them quietly disagree.
    """
    from backend.modules.ontology.entity_types import list_type_definitions
    from backend.modules.ontology.operations import list_operation_types
    from backend.modules.ontology.relationship_types import list_relationship_types

    return build_operational_model(
        list_type_definitions(session, tenant_id=project.tenant_id, project_id=project.id),
        list_operation_types(session, project_id=project.id, tenant_id=project.tenant_id),
        list_relationship_types(session, tenant_id=project.tenant_id, project_id=project.id),
    )
