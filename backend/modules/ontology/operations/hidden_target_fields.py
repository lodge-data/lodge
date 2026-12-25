"""Whether an action can run for someone who can't see every field of its target.

One rule for running an action and for offering it. An operational record's
state can reveal a hidden value, so any hidden field refuses the action there. A
world record has no state: an action that leaves the hidden fields alone runs,
and one that would read or change them is refused before anything happens,
whoever approved the run.
"""

from __future__ import annotations

import uuid
from collections import defaultdict
from collections.abc import Collection, Iterator
from typing import Any

from sqlalchemy import text
from sqlmodel import Session

from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.modules.permissions.data_access.record_admission import assert_governed

#: Adapters that take the run's inputs and never the target's own values. Every
#: other adapter works from the record itself (an agent's prompt, a function's
#: input, a message's recipients), where a missing field would pass for an empty one.
_INPUT_ONLY_ADAPTERS = frozenset({"noop", "notification", "webhook", "connector_write"})
_TARGET_WRITES = {
    "update_target_properties": "properties",
    "adjust_target_numeric_properties": "adjustments",
    "swap_entity_properties": "properties",
}
_ENTITY_WRITES = frozenset({"update_entity", "update_entity_state"})
_TARGET_FIELD_REF = "target_property_entity:"


def policy_fields(operation_type: OntologyOperationTypeDefinition) -> set[str]:
    """The target fields the action's approval policy decides on."""
    policy = operation_type.approval_policy or {}
    return {
        name
        for key in ("blocked_target_properties", "required_target_properties")
        for name in policy.get(key, [])
        if isinstance(name, str) and name
    }


def _bound_fields(node: Any) -> Iterator[str]:
    """Every target field an effect's bindings and entity refs name."""
    if isinstance(node, str):
        if node.startswith(_TARGET_FIELD_REF):
            yield node.removeprefix(_TARGET_FIELD_REF)
    elif isinstance(node, dict):
        if isinstance(node.get("target_property"), str):
            yield node["target_property"]
        for value in node.values():
            yield from _bound_fields(value)
    elif isinstance(node, list):
        for item in node:
            yield from _bound_fields(item)


def _used_fields(operation_type: OntologyOperationTypeDefinition) -> set[str]:
    """The target fields the action's policy and effects read or change."""
    used = policy_fields(operation_type)
    for effect in (operation_type.effect_schema or {}).get("effects") or []:
        used.update(_bound_fields(effect))
        kind = effect.get("kind")
        written = _TARGET_WRITES.get(kind)
        if kind in _ENTITY_WRITES and (effect.get("entity_ref") or "target") == "target":
            written = "properties"
        if written:
            used.update(effect.get(written) or [])
    return used


def hidden_fields_refuse(
    operation_type: OntologyOperationTypeDefinition, hidden: Collection[str]
) -> bool:
    """Whether an action on a world record uses a field in ``hidden``."""
    if not hidden:
        return False
    if operation_type.execution_adapter not in _INPUT_ONLY_ADAPTERS:
        return True
    return not _used_fields(operation_type).isdisjoint(hidden)


def hidden_target_fields(session: Session, ids: Collection[uuid.UUID]) -> dict[uuid.UUID, set[str]]:
    """The fields of each record the caller may not see; records without any are absent."""
    from backend.core.middleware.principal_context import worker_system_access_active

    if not ids or worker_system_access_active():
        return {}
    assert_governed(session)
    hidden: defaultdict[uuid.UUID, set[str]] = defaultdict(set)
    for entity_id, name in session.execute(
        text(
            "SELECT target_id, property_name "
            "FROM lodge_hidden_properties('entity', CAST(:ids AS uuid[]))"
        ),
        {"ids": list(ids)},
    ):
        hidden[entity_id].add(name)
    return dict(hidden)


__all__ = ["hidden_fields_refuse", "hidden_target_fields", "policy_fields"]
