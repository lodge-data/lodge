"""Field coercion, payloads, and service-call kwargs for definition writes.

These were shared between the Operations and Ontology workspace control
tools while both existed. The Operations tool has been retired into this
package; the helpers keep their own module because ``shared.py`` is the
package's public surface and these are the builders behind it.
"""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from sqlmodel import col, select

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    visible_scoped_row_or_none,
)
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_WORLD,
    SUMMARY_CARD_MAX_CHARS,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition


def _uuid(value: Any, label: str) -> uuid.UUID:
    try:
        return uuid.UUID(str(value))
    except (TypeError, ValueError) as exc:
        raise ValueError(f"{label} must be a UUID string") from exc


def _require_text(tool_input: dict[str, Any], field: str, *, max_length: int) -> str:
    value = tool_input.get(field)
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{field} is required")
    text = value.strip()
    if len(text) > max_length:
        raise ValueError(f"{field} exceeds {max_length} characters")
    return text


def _optional_text(tool_input: dict[str, Any], field: str, *, max_length: int) -> Optional[str]:
    if field not in tool_input:
        return None
    value = tool_input.get(field)
    if value is None:
        return None
    if not isinstance(value, str):
        raise ValueError(f"{field} must be a string when provided")
    text = value.strip()
    if not text:
        return None
    if len(text) > max_length:
        raise ValueError(f"{field} exceeds {max_length} characters")
    return text


def _dict_field(tool_input: dict[str, Any], field: str, default: dict[str, Any]) -> dict[str, Any]:
    value = tool_input.get(field, default)
    if value is None:
        return default
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object")
    return value


def _summary_card(tool_input: dict[str, Any], default: dict[str, Any]) -> dict[str, Any]:
    card = _dict_field(tool_input, "summary_card", default)
    if len(json.dumps(card)) > SUMMARY_CARD_MAX_CHARS:
        raise ValueError("summary_card exceeds the 16 KB limit")
    return card


def _list_field(tool_input: dict[str, Any], field: str, default: list[Any]) -> list[Any]:
    value = tool_input.get(field, default)
    if value is None:
        return default
    if not isinstance(value, list):
        raise ValueError(f"{field} must be an array")
    return value


def _workspace_payload(row: Any) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "project_id": str(row.project_id),
        "name": row.name,
        "description": row.description,
        "settings_json": row.settings_json or {},
        "created_by": str(row.created_by) if row.created_by else None,
        "archived_at": row.archived_at.isoformat() if row.archived_at else None,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def _entity_type_payload(row: EntityTypeDefinition) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "display_name": row.display_name,
        "description": row.description,
        "stratum": row.stratum,
        "parent_type": row.parent_type,
        "properties": row.properties or [],
        "operational_config": row.operational_config or {},
        # Without this the agent cannot see whether a type is on the map, so it
        # cannot diagnose an empty one -- it can only guess a mechanism, and the
        # guess it reaches for is a property named 'location', which nothing
        # reads. An unbound type reports {} rather than omitting the key, so
        # "this type is not on the map" is a readable fact rather than an
        # absence the agent has to infer.
        "geo_binding": row.geo_binding or {},
        # Kept beside geo_binding so an agent cannot mistake a valid-time
        # property for a static value merely because only the static mapping
        # was visible in its readback.
        "geo_track_binding": row.geo_track_binding or {},
        "time_binding": row.time_binding or {},
        "type_aliases": row.type_aliases or [],
        "icon": row.icon,
        "color": row.color,
        "summary_card": row.summary_card or {},
        "avatar_property": row.avatar_property,
        "deprecated_at": row.deprecated_at.isoformat() if row.deprecated_at else None,
    }


def _relationship_type_payload(row: RelationshipTypeDefinition) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "display_name": row.display_name,
        "description": row.description,
        "from_entity_type": row.from_entity_type,
        "to_entity_type": row.to_entity_type,
        "cardinality": row.cardinality,
        "properties": row.properties or [],
        "predicate_aliases": row.predicate_aliases or [],
        "inference_enabled": row.inference_enabled,
        "inference_policy": row.inference_policy or {},
        "deprecated_at": row.deprecated_at.isoformat() if row.deprecated_at else None,
    }


def _operation_type_payload(row: OntologyOperationTypeDefinition) -> dict[str, Any]:
    return {
        "id": str(row.id),
        "name": row.name,
        "display_name": row.display_name,
        "description": row.description,
        "target_entity_type": row.target_entity_type,
        "parameter_schema": row.parameter_schema or {},
        "allowed_source_states": row.allowed_source_states or [],
        "resulting_state": row.resulting_state,
        "approval_policy": row.approval_policy or {},
        "side_effect_kind": row.side_effect_kind,
        "execution_adapter": row.execution_adapter,
        "adapter_config": row.adapter_config or {},
        "effect_schema": row.effect_schema or {},
        "status": row.status,
        "created_by": str(row.created_by) if row.created_by else None,
        "created_at": row.created_at.isoformat(),
        "updated_at": row.updated_at.isoformat(),
    }


def _resolve_workspace_row(
    session,
    model,
    project_id: uuid.UUID,
    workspace_id: uuid.UUID,
    *,
    label: str,
):
    """Load a project-scoped, non-archived workspace row of any kind.

    Resolution goes through the branch-visible lookup rather than a primary-key
    fetch: once a branch has forked a Main-owned workspace, the operator still
    holds the Main id, and ``session.get`` would hand back the Main row and
    report the branch's own edits as belonging to a different workspace.
    """
    row = visible_scoped_row_or_none(session, model, workspace_id)
    if row is None or row.project_id != project_id:
        raise ValueError(f"{label} {workspace_id} not found")
    if row.archived_at is not None:
        raise ValueError(f"{label} {workspace_id} is archived")
    return row


# ---------------------------------------------------------------------------
# Definition kwargs builders.

#: Every entity-type field the control tool can write, in one place.
#:
#: The create and update builders below are both checked against this by
#: ``backend/tests/contracts/agent/test_entity_type_field_ladder_contract.py``.
#: A field that lands in one ladder and not the other is the defect this
#: constant exists to prevent: the tool accepts it, reports the row back with
#: the field rendered honestly from the unchanged row, and the caller reads
#: success plus an old value as "this field is immutable".
ENTITY_TYPE_WRITABLE_FIELDS = (
    "display_name",
    "description",
    "properties",
    "operational_config",
    "geo_binding",
    "geo_track_binding",
    "time_binding",
    "type_aliases",
    "stratum",
    "parent_type",
    "icon",
    "color",
    "summary_card",
    "avatar_property",
)

#: Fields ``update_type_definition`` can blank via ``clear_fields``, and that a
#: caller therefore clears by sending an explicit null or empty string. The
#: dict-valued bindings are absent deliberately: ``{}`` already IS their unbound
#: value, so they need no second channel. These are scalars coerced
#: through ``_optional_text``, which maps "" and null alike to None -- the
#: service's "don't touch" -- so without this they cannot be blanked at all.
ENTITY_TYPE_CLEARABLE_FIELDS = ("parent_type", "icon", "color", "avatar_property")


def _explicit_clear_fields(tool_input: dict[str, Any]) -> set[str]:
    """Which clearable fields the caller explicitly blanked.

    Present-and-empty is the only way to say "remove this" for a scalar: the
    coercers cannot distinguish it from absent, because both become None.
    """

    return {
        field
        for field in ENTITY_TYPE_CLEARABLE_FIELDS
        if field in tool_input and not str(tool_input.get(field) or "").strip()
    }


def _entity_type_create_kwargs(tool_input: dict[str, Any]) -> dict[str, Any]:
    """The create half of the entity-type ladder.

    Sits beside the update half so the two are diffable at a glance, the way
    the relationship-type pair below already is. It lived inline in
    ``control_definition_actions`` while the update half lived here, which is
    how ``stratum`` came to be handled by one and dropped by the other.

    ``name`` is create-only: it is scope-immutable afterwards, so the update
    ladder uses it to find the row rather than to write it.
    """

    return {
        "name": _require_text(tool_input, "name", max_length=64),
        "display_name": _require_text(tool_input, "display_name", max_length=128),
        "description": _optional_text(tool_input, "description", max_length=4096),
        "properties": _list_field(tool_input, "properties", []),
        "operational_config": _dict_field(tool_input, "operational_config", {}),
        "geo_binding": _dict_field(tool_input, "geo_binding", {}),
        "geo_track_binding": _dict_field(tool_input, "geo_track_binding", {}),
        "time_binding": _dict_field(tool_input, "time_binding", {}),
        "type_aliases": _list_field(tool_input, "type_aliases", []),
        "stratum": _optional_text(tool_input, "stratum", max_length=32) or STRATUM_WORLD,
        "parent_type": _optional_text(tool_input, "parent_type", max_length=64),
        "icon": _optional_text(tool_input, "icon", max_length=64),
        "color": _optional_text(tool_input, "color", max_length=7),
        "summary_card": _summary_card(tool_input, {}),
        "avatar_property": _optional_text(tool_input, "avatar_property", max_length=128),
    }


def _entity_type_update_kwargs(
    tool_input: dict[str, Any], row: EntityTypeDefinition
) -> dict[str, Any]:
    return {
        "display_name": _optional_text(tool_input, "display_name", max_length=128),
        "description": (
            _optional_text(tool_input, "description", max_length=4096)
            if "description" in tool_input
            else None
        ),
        "properties": (
            _list_field(tool_input, "properties", row.properties or [])
            if "properties" in tool_input
            else None
        ),
        "operational_config": (
            _dict_field(tool_input, "operational_config", row.operational_config or {})
            if "operational_config" in tool_input
            else None
        ),
        # Absent means "don't touch"; ``{}`` means unbind, which is exactly what
        # ``update_type_definition`` reads it as. The bindings are therefore
        # absent from ``ENTITY_TYPE_CLEARABLE_FIELDS``: ``{}`` already IS the
        # unbound value ``validate_geo_binding`` accepts, so routing them
        # through ``clear_fields`` too would be a second thing to keep correct.
        "geo_binding": (
            _dict_field(tool_input, "geo_binding", row.geo_binding or {})
            if "geo_binding" in tool_input
            else None
        ),
        "geo_track_binding": (
            _dict_field(tool_input, "geo_track_binding", row.geo_track_binding or {})
            if "geo_track_binding" in tool_input
            else None
        ),
        "time_binding": (
            _dict_field(tool_input, "time_binding", row.time_binding or {})
            if "time_binding" in tool_input
            else None
        ),
        # ``defer_geo_placement`` is deliberately NOT here. It is a promise to
        # finish the placement, and only the ontology workspace has the action
        # that keeps it -- threading it through this shared builder would let
        # the operations workspace strand a type bound-but-unplaced with no way
        # to complete the pass from the tool that started it. That path passes
        # it explicitly instead.
        "type_aliases": (
            _list_field(tool_input, "type_aliases", row.type_aliases or [])
            if "type_aliases" in tool_input
            else None
        ),
        # Sent independently of ``parent_type``: the service re-validates the
        # resulting pair, so one arrives checked against the type's stored
        # value for the other.
        "stratum": _optional_text(tool_input, "stratum", max_length=32),
        "parent_type": (
            _optional_text(tool_input, "parent_type", max_length=64)
            if "parent_type" in tool_input
            else None
        ),
        "icon": (
            _optional_text(tool_input, "icon", max_length=64) if "icon" in tool_input else None
        ),
        "color": (
            _optional_text(tool_input, "color", max_length=7) if "color" in tool_input else None
        ),
        "summary_card": (
            _summary_card(tool_input, row.summary_card or {})
            if "summary_card" in tool_input
            else None
        ),
        "avatar_property": (
            _optional_text(tool_input, "avatar_property", max_length=128)
            if "avatar_property" in tool_input
            else None
        ),
        "clear_fields": _explicit_clear_fields(tool_input),
    }


def _relationship_type_create_kwargs(tool_input: dict[str, Any]) -> dict[str, Any]:
    return {
        "name": _require_text(tool_input, "name", max_length=64),
        "display_name": _require_text(tool_input, "display_name", max_length=128),
        "description": _optional_text(tool_input, "description", max_length=4096),
        "from_entity_type": _require_text(tool_input, "from_entity_type", max_length=64),
        "to_entity_type": _require_text(tool_input, "to_entity_type", max_length=64),
        "cardinality": _require_text(tool_input, "cardinality", max_length=32),
        "properties": _list_field(tool_input, "properties", []),
        "predicate_aliases": _list_field(tool_input, "predicate_aliases", []),
        "inference_enabled": bool(tool_input.get("inference_enabled", False)),
        "inference_policy": _dict_field(tool_input, "inference_policy", {}),
    }


def _relationship_type_update_kwargs(
    tool_input: dict[str, Any], row: RelationshipTypeDefinition
) -> dict[str, Any]:
    return {
        "display_name": _optional_text(tool_input, "display_name", max_length=128),
        "description": (
            _optional_text(tool_input, "description", max_length=4096)
            if "description" in tool_input
            else None
        ),
        "from_entity_type": (
            _optional_text(tool_input, "from_entity_type", max_length=64)
            if "from_entity_type" in tool_input
            else None
        ),
        "to_entity_type": (
            _optional_text(tool_input, "to_entity_type", max_length=64)
            if "to_entity_type" in tool_input
            else None
        ),
        "cardinality": (
            _optional_text(tool_input, "cardinality", max_length=32)
            if "cardinality" in tool_input
            else None
        ),
        "properties": (
            _list_field(tool_input, "properties", row.properties or [])
            if "properties" in tool_input
            else None
        ),
        "predicate_aliases": (
            _list_field(tool_input, "predicate_aliases", row.predicate_aliases or [])
            if "predicate_aliases" in tool_input
            else None
        ),
        "inference_enabled": (
            bool(tool_input.get("inference_enabled")) if "inference_enabled" in tool_input else None
        ),
        "inference_policy": (
            _dict_field(tool_input, "inference_policy", row.inference_policy or {})
            if "inference_policy" in tool_input
            else None
        ),
    }


def _resolve_type_by_id_or_name(
    session,
    model,
    *,
    project_id: uuid.UUID,
    type_id: Any = None,
    name: Any = None,
    label: str,
):
    if type_id:
        # Branch-visible, not a primary-key fetch. Once a branch has forked a
        # definition the fork owns a new id while the operator still holds the
        # Main id, so ``session.get`` hands back the Main row and the agent's
        # edit lands on Main from inside a branch.
        row = visible_scoped_row_or_none(session, model, _uuid(type_id, f"{label}_id"))
        if row is None or row.project_id != project_id:
            raise ValueError(f"{label} {type_id} not found")
        return row
    if isinstance(name, str) and name.strip():
        # Same reasoning by name. Without the scope clause this matches the
        # Main row and the branch's own copy indifferently; the ordering is
        # what makes the branch row win when both are visible, mirroring
        # ``get_type_definition_by_name``.
        row = session.scalar(
            select(model)
            .where(
                model.project_id == project_id,
                model.name == name.strip(),
            )
            .where(branch_scope_clause(model))
            .order_by(col(model.project_branch_id).desc().nullslast())
        )
        if row is not None:
            return row
    raise ValueError(f"{label}_id or name is required")
