"""Derive the operator-editable surface of a pending operation run.

For a pending run the reviewer may edit two things before deciding:

* the run's **parameters** - the non-readonly properties declared in the
  operation type's ``parameter_schema``; and
* the **target entity's properties** - only those the operation's effects read
  via a ``{"target_property": "X"}`` reference, minus any marked readonly.

This mirrors the frontend ``collectTargetProperties`` logic (first-seen order,
recursive walk of the effect schema) so the review panel and the server agree
on exactly which fields are editable. A property is treated as readonly if it
is marked ``"readOnly": true`` (or legacy ``"readonly": true``) at its
schema/reference site, such as a computed ``provider_message_id``.
"""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import (
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)


class EditableParameterField(BaseModel):
    name: str
    label: str
    readonly: bool
    value: Any = None
    # The JSON-schema fragment for this property, so the review panel can pick
    # an input type and title without re-deriving them.
    schema_fragment: dict[str, Any]
    resolved_entity_name: str | None = None


class EditableTargetProperty(BaseModel):
    name: str
    readonly: bool
    value: Any = None


class EditableSurface(BaseModel):
    parameters: list[EditableParameterField]
    target_properties: list[EditableTargetProperty]


def _parameter_properties(operation_type: OntologyOperationTypeDefinition) -> dict[str, Any]:
    schema = operation_type.parameter_schema or {}
    props = schema.get("properties") if isinstance(schema, dict) else None
    if not isinstance(props, dict):
        return {}
    return {str(key): (value if isinstance(value, dict) else {}) for key, value in props.items()}


def parameter_is_readonly(operation_type: OntologyOperationTypeDefinition, name: str) -> bool:
    """True when the named parameter is declared read-only (or absent from
    the schema, which is not editable either)."""
    props = _parameter_properties(operation_type)
    if name not in props:
        return True
    return bool(props[name].get("readOnly") is True or props[name].get("readonly") is True)


def editable_target_properties(
    operation_type: OntologyOperationTypeDefinition,
) -> dict[str, bool]:
    """Map every ``target_property`` the effects reference to whether it is
    readonly, in first-seen order. Editable target properties are the keys
    whose value is ``False``."""
    schema = operation_type.effect_schema or {}
    effects = schema.get("effects") if isinstance(schema, dict) else None
    found: dict[str, bool] = {}

    def visit(node: Any) -> None:
        if isinstance(node, list):
            for item in node:
                visit(item)
            return
        if not isinstance(node, dict):
            return
        ref = node.get("target_property")
        if isinstance(ref, str) and ref:
            readonly = node.get("readonly") is True or node.get("readOnly") is True
            # A property is readonly if ANY of its reference sites marks it so.
            found[ref] = found.get(ref, False) or readonly
            return
        for value in node.values():
            visit(value)

    visit(effects if isinstance(effects, list) else [])
    return found


def _parameter_label(name: str, schema_fragment: dict[str, Any]) -> str:
    title = schema_fragment.get("title")
    if isinstance(title, str) and title.strip():
        return title.strip().removesuffix(" (entity id)").removesuffix(" (Entity ID)")
    return name.replace("_", " ").strip().title() or name


def derive_editable_surface(
    operation_type: OntologyOperationTypeDefinition,
    run: OntologyOperationRun,
    target: Entity,
    *,
    rendered_properties: dict[str, Any],
    values_withheld: bool,
) -> EditableSurface:
    """The editable fields for a run: non-readonly parameters UNION the
    effect-referenced target properties (minus readonly), each prefilled with
    its current value so the panel can render inputs.

    ``rendered_properties`` are the target's properties as the caller reads
    them: protected values appear only when the caller is cleared for them.
    ``values_withheld`` says the target holds a protected value the caller may
    not read."""
    parameters = run.parameters or {}
    parameter_fields: list[EditableParameterField] = []
    for name, fragment in _parameter_properties(operation_type).items():
        parameter_fields.append(
            EditableParameterField(
                name=name,
                label=_parameter_label(name, fragment),
                readonly=parameter_is_readonly(operation_type, name),
                value=parameters.get(name),
                schema_fragment=fragment,
            )
        )

    # The values come from the caller's governed read, never from the stored
    # row: for an email operation the effect-referenced ones are ``subject``,
    # ``body`` and the recipient list, and the route returning this surface is
    # gated on read grade.
    target_fields = [
        EditableTargetProperty(
            name=name,
            # A field the caller may not READ must not be submittable either: the
            # form would send back an empty value over the real one. When the
            # target withholds a protected value, every referenced field the
            # caller does not see is treated as possibly that value.
            readonly=readonly or (values_withheld and name not in rendered_properties),
            value=rendered_properties.get(name),
        )
        for name, readonly in editable_target_properties(operation_type).items()
    ]
    return EditableSurface(parameters=parameter_fields, target_properties=target_fields)
