"""Structural validation for operation graph-effect definitions."""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, TypeVar

from backend.modules.ontology.operations.effects_refs import RUN_BINDING_FIELDS, multi_ref_fields
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.property_writes.action_writes import is_dated_binding

#: Binding keys whose value a run decides (its parameters, target, or own facts).
RUN_SELECTOR_KEYS = frozenset(
    {"parameter", "target_property", "run", "target_entity_id", "operation_run_id", "now"}
)

#: Agent- and API-facing description of every ``RUN_SELECTOR_KEYS`` binding,
#: kept beside the set so a new selector cannot ship undocumented.
VALUE_BINDING_GUIDANCE = (
    "Property values bind {'parameter': '<name>'}; {'target_property': '<name>'}, "
    "the target's live value when the action applies (keep it as the previous "
    "value so a restore action can write it back); {'run': '<field>'}; "
    "{'now': true}, the apply instant; {'target_entity_id': true}; or "
    "{'operation_run_id': true}, the same as {'run': 'id'}. "
    "'$parameter' and template strings are invalid. "
)

#: The run selectors a related-entity item binding may use besides ``item_field``
#: and ``value``: who did what to the run, and when (``operation_run_id`` is the
#: same fact as ``{"run": "id"}``). Every item renders the same run's facts. The
#: operation's other parameters and its target stay refused: an item renders
#: from itself.
RELATED_ITEM_RUN_SELECTORS = frozenset({"run", "now", "operation_run_id"})

#: Effects whose ``properties`` are entity properties written by the action
#: write path, where a time-varying value may bind its ``valid_from``.
_DATED_PROPERTY_KINDS = frozenset(
    {
        "update_target_properties",
        "create_entity",
        "update_entity",
        "update_entity_state",
        "upsert_related_entities",
    }
)

_EFFECT_FIELDS = {
    "update_target_properties": {"properties"},
    "adjust_target_numeric_properties": {"adjustments"},
    "swap_entity_properties": {"entity_ref", "properties"},
    "create_entity": {"entity_type", "ref", "canonical_name", "properties", "state"},
    "update_entity": {"entity_ref", "exclude_refs", "state", "properties"},
    "update_entity_state": {"entity_ref", "exclude_refs", "state", "properties"},
    "create_relationship": {
        "relationship_type",
        "from_ref",
        "to_ref",
        "exclude_refs",
        "properties",
    },
    "update_relationship": {
        "relationship_ref",
        "relationship_type",
        "from_ref",
        "to_ref",
        "exclude_refs",
        "properties",
    },
    "delete_relationship": {
        "relationship_ref",
        "relationship_type",
        "from_ref",
        "to_ref",
        "exclude_refs",
    },
    "upsert_related_entities": {
        "entity_type",
        "relationship_type",
        "direction",
        "relationship_direction",
        "parameter",
        "identity_field",
        "identity_property",
        "canonical_name_field",
        "state",
        "state_item_field",
        "required_item_fields",
        "max_items",
        "properties",
        "relationship_properties",
        "item_links",
    },
}

#: Every effect kind an operation may declare.
EFFECT_KINDS = frozenset(_EFFECT_FIELDS)
#: The effect kinds that can move a record's state (``update_entity`` only
#: when it carries a ``state``).
STATE_EFFECT_KINDS = frozenset({"update_entity", "update_entity_state"})
MAX_ITEM_LINKS = 16
MAX_EXCLUDE_REFS = 16
_ITEM_LINK_FIELDS = {
    "relationship_type",
    "entity_type",
    "item_field",
    "match",
    "match_property",
    "direction",
    "relationship_properties",
}
_ITEM_LINK_DIRECTIONS = {"related_to_linked", "linked_to_related"}
_ITEM_LINK_MATCHES = {"id", "property"}


_End = TypeVar("_End")


@dataclass(frozen=True)
class ItemLink:
    """One extra link from each upserted item to an existing record named in the item.

    ``match='id'`` reads an entity id from ``item_field``. ``match='property'``
    finds the ``entity_type`` record whose ``match_property`` equals the item
    value, compared ignoring case.
    """

    relationship_type: str
    entity_type: str
    item_field: str
    match: str
    match_property: str | None
    direction: str
    relationship_properties: dict[str, Any]

    def oriented(self, related: _End, linked: _End) -> tuple[_End, _End]:
        """Return ``(from, to)`` for a link between the upserted and the named record."""
        return (related, linked) if self.direction == "related_to_linked" else (linked, related)


def related_item_links(effect: dict[str, Any]) -> list[ItemLink]:
    """Parse and structurally validate an effect's ``item_links``."""
    raw_links = effect.get("item_links")
    if raw_links is None:
        return []
    if not isinstance(raw_links, list) or not 1 <= len(raw_links) <= MAX_ITEM_LINKS:
        raise OperationValidationError(
            f"item_links must be an array of 1 to {MAX_ITEM_LINKS} link definitions"
        )
    links = [_item_link(raw, prefix=f"item_links[{index}]") for index, raw in enumerate(raw_links)]
    seen: set[tuple[str, str, str]] = set()
    for index, link in enumerate(links):
        key = (link.relationship_type, link.entity_type, link.item_field)
        if key in seen:
            raise OperationValidationError(
                f"item_links[{index}] repeats relationship_type {link.relationship_type!r} "
                f"to {link.entity_type!r} from item_field {link.item_field!r}"
            )
        seen.add(key)
    return links


def _item_link(raw: Any, *, prefix: str) -> ItemLink:
    if not isinstance(raw, dict):
        raise OperationValidationError(f"{prefix} must be an object")
    extra = set(raw) - _ITEM_LINK_FIELDS
    if extra:
        raise OperationValidationError(f"{prefix} has unknown keys: {', '.join(sorted(extra))}")
    for name in ("relationship_type", "entity_type", "item_field"):
        if not _field_name(raw.get(name)):
            raise OperationValidationError(f"{prefix}.{name} must be a non-empty name")
    match = raw.get("match")
    if match not in _ITEM_LINK_MATCHES:
        raise OperationValidationError(f"{prefix}.match must be 'id' or 'property'")
    match_property = raw.get("match_property")
    if match == "property" and not _field_name(match_property):
        raise OperationValidationError(
            f"{prefix}.match_property is required when match is 'property'"
        )
    if match == "id" and match_property is not None:
        raise OperationValidationError(
            f"{prefix}.match_property applies only when match is 'property'"
        )
    direction = raw.get("direction", "related_to_linked")
    if direction not in _ITEM_LINK_DIRECTIONS:
        raise OperationValidationError(
            f"{prefix}.direction must be related_to_linked or linked_to_related"
        )
    relationship_properties = raw.get("relationship_properties") or {}
    _validate_rendered_map(relationship_properties, prefix=f"{prefix}.relationship_properties")
    _validate_related_item_map(relationship_properties, prefix=f"{prefix}.relationship_properties")
    return ItemLink(
        relationship_type=str(raw["relationship_type"]).strip(),
        entity_type=str(raw["entity_type"]).strip(),
        item_field=str(raw["item_field"]).strip(),
        match=str(match),
        match_property=str(match_property).strip() if match == "property" else None,
        direction=str(direction),
        relationship_properties=dict(relationship_properties),
    )


def _field_name(value: Any) -> bool:
    return isinstance(value, str) and bool(value.strip()) and len(value) <= 128


def related_entity_direction(effect: dict[str, Any]) -> str:
    if "relationship_direction" in effect:
        if "direction" in effect or effect["relationship_direction"] != "from_related":
            raise OperationValidationError(
                "relationship_direction supports only 'from_related' and cannot be combined "
                "with direction; use direction for other orientations"
            )
        return "related_to_target"
    direction = effect.get("direction", "related_to_target")
    if not isinstance(direction, str) or direction not in {
        "related_to_target",
        "target_to_related",
    }:
        raise OperationValidationError("direction must be related_to_target or target_to_related")
    return direction


def moves_target_state(effect: Any) -> bool:
    """Whether an effect moves the action target's own state."""
    if not isinstance(effect, dict) or effect.get("kind") not in STATE_EFFECT_KINDS:
        return False
    if effect["kind"] == "update_entity" and "state" not in effect:
        return False
    return str(effect.get("entity_ref") or "target") == "target"


def validate_effect_shape(schema: dict[str, Any]) -> None:
    """Reject ignored fields before an operation can run an external adapter."""
    if not isinstance(schema, dict):
        raise OperationValidationError("effect_schema must be an object")
    unknown = set(schema) - {"version", "effects"}
    if unknown:
        raise OperationValidationError(
            f"effect_schema has unknown keys: {', '.join(sorted(unknown))}; "
            "declare writes in the effects array"
        )
    version = schema.get("version", 1)
    if type(version) is not int or version != 1:
        raise OperationValidationError("effect_schema.version must be 1")
    effects = schema.get("effects", [])
    if not isinstance(effects, list):
        raise OperationValidationError("effect_schema.effects must be a list")
    for idx, effect in enumerate(effects):
        if not isinstance(effect, dict):
            raise OperationValidationError(f"effect_schema.effects[{idx}] must be an object")
        kind = effect.get("kind")
        if not isinstance(kind, str) or kind not in _EFFECT_FIELDS:
            raise OperationValidationError(
                f"effect_schema.effects[{idx}].kind {kind!r} is not an effect kind; use one "
                f"of {', '.join(sorted(EFFECT_KINDS))}"
            )
        extra = set(effect) - _EFFECT_FIELDS[kind] - {"kind"}
        if extra:
            raise OperationValidationError(
                f"effect_schema.effects[{idx}] has unknown keys: {', '.join(sorted(extra))}; "
                f"a {kind} effect takes {', '.join(sorted(_EFFECT_FIELDS[kind]))}"
            )
        _validate_fan_out(effect, kind=kind, prefix=f"effect_schema.effects[{idx}]")
        if kind == "update_target_properties" and not effect.get("properties"):
            raise OperationValidationError(f"effect_schema.effects[{idx}].properties is required")
        if kind == "upsert_related_entities":
            related_entity_direction(effect)
            try:
                related_item_links(effect)
            except OperationValidationError as exc:
                raise OperationValidationError(f"effect_schema.effects[{idx}].{exc}") from exc
        if kind == "create_entity" and "canonical_name" in effect:
            _validate_rendered_value(
                effect["canonical_name"], prefix=f"effect_schema.effects[{idx}].canonical_name"
            )
        if kind == "create_entity" and "state" in effect:
            if not isinstance(effect["state"], str) or not effect["state"].strip():
                raise OperationValidationError(
                    f"effect_schema.effects[{idx}].state must be a state name"
                )
        for field in ("properties", "relationship_properties", "adjustments"):
            if field in effect and not (kind == "swap_entity_properties" and field == "properties"):
                _validate_rendered_map(
                    effect[field],
                    prefix=f"effect_schema.effects[{idx}].{field}",
                    dated=field == "properties" and kind in _DATED_PROPERTY_KINDS,
                )
                if kind == "upsert_related_entities" and field != "adjustments":
                    _validate_related_item_map(
                        effect[field], prefix=f"effect_schema.effects[{idx}].{field}"
                    )


def _validate_fan_out(effect: dict[str, Any], *, kind: str, prefix: str) -> None:
    """Where an effect may name several records, and what it may leave out.

    ``linked_all:`` and ``param_all:`` refs name any number of records. A
    relationship effect fans out over one side only, since both would mean
    every pairing. ``exclude_refs`` drops records from the fanned-out side,
    so it needs one.
    """
    multi = multi_ref_fields(effect)
    if len(multi) > 1:
        raise OperationValidationError(
            f"{prefix} names several records on both from_ref and to_ref; fan out over one side"
        )
    if (
        multi
        and kind in {"update_relationship", "delete_relationship"}
        and effect.get("relationship_ref")
    ):
        raise OperationValidationError(
            f"{prefix}.relationship_ref names one link; drop it to update or delete the links "
            f"{multi[0]} names"
        )
    if "exclude_refs" not in effect:
        return
    excluded = effect["exclude_refs"]
    if (
        not isinstance(excluded, list)
        or not 1 <= len(excluded) <= MAX_EXCLUDE_REFS
        or any(not isinstance(ref, str) or not ref.strip() for ref in excluded)
    ):
        raise OperationValidationError(
            f"{prefix}.exclude_refs must be an array of 1 to {MAX_EXCLUDE_REFS} entity refs"
        )
    if not multi:
        raise OperationValidationError(
            f"{prefix}.exclude_refs needs a ref that names several records "
            "(linked_all:<relationship> or param_all:<parameter>) to leave records out of"
        )


def _validate_rendered_map(value: Any, *, prefix: str, dated: bool = False) -> None:
    """Check each binding of a property map.

    ``dated`` maps write entity properties through the action write path, which
    honors ``{"value": ..., "valid_from": ...}`` for a time-varying property; no
    other map has anywhere to put the date, so there it is refused like any
    other malformed binding.
    """

    if not isinstance(value, dict):
        raise OperationValidationError(f"{prefix} must be an object")
    for property_name, selector in value.items():
        if not isinstance(property_name, str) or not property_name.strip():
            raise OperationValidationError(f"{prefix} property names must be non-empty strings")
        item_prefix = f"{prefix}.{property_name}"
        if dated and is_dated_binding(selector):
            # A time-varying value and when it began; each half is a binding.
            _validate_rendered_value(selector["value"], prefix=f"{item_prefix}.value")
            _validate_rendered_value(selector["valid_from"], prefix=f"{item_prefix}.valid_from")
            continue
        _validate_rendered_value(selector, prefix=item_prefix)


def _validate_rendered_value(value: Any, *, prefix: str) -> None:
    if isinstance(value, str) and re.search(r"\{\{\s*(?:parameters\.|actor\.|now\b)", value):
        raise OperationValidationError(
            f"{prefix} must use a parameter, run, or now binding, not a template string"
        )
    if not isinstance(value, dict):
        return
    if "$parameter" in value:
        raise OperationValidationError(f"{prefix} must use 'parameter', not '$parameter'")
    if "item_field" in value and "value" in value:
        raise OperationValidationError(f"{prefix} cannot declare both item_field and value")
    selectors = RUN_SELECTOR_KEYS | {"value"}
    metadata = {"readonly", "readOnly"} if "target_property" in value else set()
    if set(value) & selectors and len(set(value) - metadata) != 1:
        raise OperationValidationError(f"{prefix} binding must contain exactly one selector")
    if any(key in value and not isinstance(value[key], bool) for key in metadata):
        raise OperationValidationError(f"{prefix} read-only markers must be boolean")
    if "parameter" in value:
        parameter = value.get("parameter")
        if not isinstance(parameter, str) or not parameter.strip():
            raise OperationValidationError(f"{prefix}.parameter must be a non-empty field name")
    if "target_property" in value and (
        not isinstance(value["target_property"], str) or not value["target_property"].strip()
    ):
        raise OperationValidationError(f"{prefix}.target_property must be a non-empty field name")
    for selector in ("now", "target_entity_id", "operation_run_id"):
        if selector in value and value[selector] is not True:
            raise OperationValidationError(f"{prefix}.{selector} must be true")
    run_field = value.get("run")
    if "run" in value and not (isinstance(run_field, str) and run_field in RUN_BINDING_FIELDS):
        raise OperationValidationError(
            f"{prefix}.run {run_field!r} is not a run field; use one of "
            f"{', '.join(sorted(RUN_BINDING_FIELDS))}"
        )


def _validate_related_item_map(value: dict[str, Any], *, prefix: str) -> None:
    for property_name, selector in value.items():
        if not isinstance(property_name, str) or not property_name.strip():
            raise OperationValidationError(f"{prefix} property names must be non-empty strings")
        if is_dated_binding(selector):
            # Each half renders from the item like any property value.
            _validate_related_item_map(
                {f"{property_name}.{half}": selector[half] for half in ("value", "valid_from")},
                prefix=prefix,
            )
            continue
        if isinstance(selector, dict) and set(selector) & (
            RUN_SELECTOR_KEYS - RELATED_ITEM_RUN_SELECTORS
        ):
            raise OperationValidationError(
                f"{prefix}.{property_name} cannot bind a parameter or the target; related-entity "
                "properties render from item_field, value, run, now, or operation_run_id"
            )
        if not isinstance(selector, dict) or "item_field" not in selector:
            continue
        if len(selector) != 1:
            raise OperationValidationError(
                f"{prefix}.{property_name} item_field binding must contain no other keys"
            )
        item_field = selector.get("item_field")
        if not isinstance(item_field, str) or not item_field.strip() or len(item_field) > 128:
            raise OperationValidationError(
                f"{prefix}.{property_name}.item_field must be a non-empty field name"
            )
