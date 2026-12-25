"""Validation for ontology operation graph effect schemas."""

from __future__ import annotations

from typing import Any

from sqlmodel import Session

from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.effect_property_validation import (
    effect_property_target_type,
    validate_effect_properties,
)
from backend.modules.ontology.operations.effect_shapes import (
    STATE_EFFECT_KINDS,
    ItemLink,
    related_entity_direction,
    related_item_links,
    validate_effect_shape,
)
from backend.modules.ontology.operations.effects_parsing import _uuid_from_value
from backend.modules.ontology.operations.effects_refs import (
    ENTITY_REF_FIELDS,
    ENTITY_REF_FORMS,
    is_multi_ref,
)
from backend.modules.ontology.operations.effects_state import STATE_BINDING_KEYS
from backend.modules.ontology.operations.effects_type_lookup import _active_relationship_type
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    active_entity_type_named,
    require_starting_state,
    state_names,
)


def validate_effect_preflight(session: Session, operation: OntologyOperationTypeDefinition) -> None:
    """Validate stored effects before an adapter can perform an external write."""
    from backend.modules.ontology.operations.effects_type_lookup import _require_active_entity_type

    schema = operation.effect_schema or {}
    validate_effect_shape(schema)
    for effect in schema.get("effects", []):
        if effect.get("kind") == "create_entity" and "state" in effect:
            entity_type = _require_active_entity_type(
                session, operation, str(effect.get("entity_type") or "")
            )
            require_starting_state(entity_type, effect["state"], field="create_entity.state")


def validate_effect_schema(
    session: Session,
    *,
    project: Project,
    target_entity_type: str,
    effect_schema: dict[str, Any],
    parameter_schema: dict[str, Any] | None = None,
    resulting_state: str | None = None,
) -> None:
    validate_effect_shape(effect_schema)
    effects = effect_schema.get("effects", [])
    created_refs: set[str] = set()
    created_types: dict[str, str] = {}
    for idx, effect in enumerate(effects):
        _validate_effect_definition(
            session,
            project=project,
            target_entity_type=target_entity_type,
            effect=effect,
            created_refs=created_refs,
            idx=idx,
        )
        _validate_list_parameters(
            effect, parameter_schema=parameter_schema or {}, prefix=f"effect_schema.effects[{idx}]"
        )
        if effect.get("kind") == "create_entity" and effect.get("ref"):
            created_types[str(effect["ref"])] = str(effect.get("entity_type") or "")
        written_type = effect_property_target_type(
            effect, target_entity_type=target_entity_type, created_types=created_types
        )
        if written_type:
            validate_effect_properties(
                session,
                project=project,
                entity_type=written_type,
                properties=effect.get("properties"),
                prefix=f"effect_schema.effects[{idx}]",
            )
        if effect.get("kind") in STATE_EFFECT_KINDS:
            _validate_effect_state(
                effect,
                prefix=f"effect_schema.effects[{idx}]",
                parameter_schema=parameter_schema or {},
                resulting_state=resulting_state,
            )


def _validate_effect_definition(
    session: Session,
    *,
    project: Project,
    target_entity_type: str,
    effect: dict[str, Any],
    created_refs: set[str],
    idx: int,
) -> None:
    kind = effect.get("kind")
    if kind == "adjust_target_numeric_properties":
        adjustments = effect.get("adjustments")
        if not isinstance(adjustments, dict) or not adjustments:
            raise OperationValidationError(
                f"effect_schema.effects[{idx}].adjustments must be a non-empty object"
            )
        return
    if kind == "swap_entity_properties":
        properties = effect.get("properties")
        if (
            not isinstance(properties, list)
            or not properties
            or len(properties) > 32
            or any(
                not isinstance(name, str) or not name.strip() or len(name) > 128
                for name in properties
            )
            or len(set(properties)) != len(properties)
        ):
            raise OperationValidationError(
                f"effect_schema.effects[{idx}].properties must contain 1 to 32 "
                "unique property names"
            )
        _validate_entity_ref(effect.get("entity_ref"), created_refs, allow_target=False)
        return
    if kind == "create_entity":
        entity_type = _required_type_name(effect.get("entity_type"), "entity_type")
        created_type = active_entity_type_named(
            session, tenant_id=project.tenant_id, project_id=project.id, name=entity_type
        )
        if created_type is None:
            raise OperationValidationError(f"effect entity_type {entity_type!r} is not active")
        if "state" in effect:
            require_starting_state(created_type, effect["state"], field="create_entity.state")
        ref = _optional_ref(effect.get("ref"))
        if ref:
            if ref in created_refs:
                raise OperationValidationError(f"effect ref {ref!r} is duplicated")
            created_refs.add(ref)
        return
    if kind == "upsert_related_entities":
        _validate_related_entities_effect(
            session,
            project=project,
            target_entity_type=target_entity_type,
            effect=effect,
            idx=idx,
        )
        return
    if kind in STATE_EFFECT_KINDS:
        _validate_entity_ref(
            effect.get("entity_ref"), created_refs, allow_target=True, allow_multi=True
        )
        _validate_excluded_refs(effect, created_refs)
        return
    if kind == "create_relationship":
        relationship_type = _required_type_name(
            effect.get("relationship_type"),
            "relationship_type",
        )
        _active_relationship_type(
            session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            name=relationship_type,
        )
        _validate_entity_ref(
            effect.get("from_ref"), created_refs, allow_target=True, allow_multi=True
        )
        _validate_entity_ref(
            effect.get("to_ref"), created_refs, allow_target=True, allow_multi=True
        )
        _validate_excluded_refs(effect, created_refs)
        return
    if kind in {"update_relationship", "delete_relationship"}:
        if not effect.get("relationship_ref"):
            relationship_type = _required_type_name(
                effect.get("relationship_type"),
                "relationship_type",
            )
            _active_relationship_type(
                session,
                project_id=project.id,
                tenant_id=project.tenant_id,
                name=relationship_type,
            )
            _validate_entity_ref(
                effect.get("from_ref"), created_refs, allow_target=True, allow_multi=True
            )
            _validate_entity_ref(
                effect.get("to_ref"), created_refs, allow_target=True, allow_multi=True
            )
            _validate_excluded_refs(effect, created_refs)
        return
    if kind == "update_target_properties" and target_entity_type:
        return


def _validate_effect_state(
    effect: dict[str, Any],
    *,
    prefix: str,
    parameter_schema: dict[str, Any],
    resulting_state: str | None,
) -> None:
    """A state effect names its state literally or binds it to a run value.

    A bound state is chosen by the run's output, so it may only move the
    operation's target, must bind a parameter the operation declares (a typo
    would otherwise read as "never change state"), and cannot be combined with
    ``resulting_state``, which is applied after the effects and would overwrite
    it.
    """
    state = effect.get("state")
    if state is None:
        return
    if isinstance(state, str):
        if not state.strip():
            raise OperationValidationError(f"{prefix}.state must be a non-empty state name")
        return
    if not isinstance(state, dict):
        raise OperationValidationError(f"{prefix}.state must be a state name or a binding")
    if len(state) != 1 or not set(state) <= STATE_BINDING_KEYS:
        raise OperationValidationError(
            f"{prefix}.state binding must be exactly one of "
            "{'parameter': '<name>'}, {'target_property': '<name>'}, or {'value': '<state>'}"
        )
    ((selector, name),) = state.items()
    if not isinstance(name, str) or not name.strip():
        raise OperationValidationError(f"{prefix}.state.{selector} must be a non-empty string")
    if str(effect.get("entity_ref") or "target") != "target":
        raise OperationValidationError(
            f"{prefix}.state binding may only change the target; entity_ref must be 'target'"
        )
    if resulting_state:
        raise OperationValidationError(
            f"{prefix}.state binding cannot be combined with resulting_state, which is "
            "applied after the effects and would overwrite the bound state"
        )
    declared = parameter_schema.get("properties") if isinstance(parameter_schema, dict) else None
    if selector == "parameter" and (not isinstance(declared, dict) or name not in declared):
        raise OperationValidationError(
            f"{prefix}.state binds parameter {name!r}, which parameter_schema does not declare"
        )


def _validate_related_entities_effect(
    session: Session,
    *,
    project: Project,
    target_entity_type: str,
    effect: dict[str, Any],
    idx: int,
) -> None:
    prefix = f"effect_schema.effects[{idx}]"
    entity_type = _required_type_name(effect.get("entity_type"), "entity_type")
    related_type = active_entity_type_named(
        session, tenant_id=project.tenant_id, project_id=project.id, name=entity_type
    )
    if related_type is None:
        raise OperationValidationError(f"effect entity_type {entity_type!r} is not active")
    relationship_type = _required_type_name(effect.get("relationship_type"), "relationship_type")
    relationship = _active_relationship_type(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        name=relationship_type,
    )
    direction = related_entity_direction(effect)
    expected_from, expected_to = (
        (entity_type, target_entity_type)
        if direction == "related_to_target"
        else (target_entity_type, entity_type)
    )
    _check_relationship_endpoints(relationship, expected_from, expected_to, prefix=prefix)
    for index, link in enumerate(related_item_links(effect)):
        _validate_item_link(
            session,
            project=project,
            related_entity_type=entity_type,
            link=link,
            prefix=f"{prefix}.item_links[{index}]",
        )
    for field in ("parameter", "identity_field", "canonical_name_field"):
        value = effect.get(field)
        if not isinstance(value, str) or not value.strip() or len(value) > 128:
            raise OperationValidationError(f"{prefix}.{field} must be a non-empty field name")
    identity_property = effect.get("identity_property")
    if identity_property is not None and (
        not isinstance(identity_property, str)
        or not identity_property.strip()
        or len(identity_property) > 128
    ):
        raise OperationValidationError(f"{prefix}.identity_property must be a non-empty field name")
    if "state" in effect:
        if "state_item_field" in effect:
            raise OperationValidationError(
                f"{prefix} sets both state and state_item_field; use state for one starting "
                "state for every item, or state_item_field to read each item's own"
            )
        require_starting_state(related_type, effect["state"], field=f"{prefix}.state")
    state_item_field = effect.get("state_item_field")
    if state_item_field is not None:
        if (
            not isinstance(state_item_field, str)
            or not state_item_field.strip()
            or len(state_item_field) > 128
        ):
            raise OperationValidationError(f"{prefix}.state_item_field must be a field name")
        if not related_type.operational_config.get("enabled") or not state_names(related_type):
            raise OperationValidationError(
                f"{prefix}.state_item_field requires an operational related entity type"
            )
    required = effect.get("required_item_fields") or []
    if not isinstance(required, list) or any(
        not isinstance(value, str) or not value.strip() or len(value) > 128 for value in required
    ):
        raise OperationValidationError(
            f"{prefix}.required_item_fields must be an array of field names"
        )
    max_items = effect.get("max_items", 100)
    if not isinstance(max_items, int) or isinstance(max_items, bool) or not 1 <= max_items <= 5000:
        raise OperationValidationError(f"{prefix}.max_items must be an integer from 1 to 5000")


def _validate_item_link(
    session: Session,
    *,
    project: Project,
    related_entity_type: str,
    link: ItemLink,
    prefix: str,
) -> None:
    _required_type_name(link.entity_type, f"{prefix}.entity_type")
    _required_type_name(link.relationship_type, f"{prefix}.relationship_type")
    if (
        active_entity_type_named(
            session, tenant_id=project.tenant_id, project_id=project.id, name=link.entity_type
        )
        is None
    ):
        raise OperationValidationError(f"{prefix}.entity_type {link.entity_type!r} is not active")
    relationship = _active_relationship_type(
        session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        name=link.relationship_type,
    )
    expected_from, expected_to = link.oriented(related_entity_type, link.entity_type)
    _check_relationship_endpoints(relationship, expected_from, expected_to, prefix=prefix)


def _check_relationship_endpoints(
    relationship: RelationshipTypeDefinition,
    expected_from: str,
    expected_to: str,
    *,
    prefix: str,
) -> None:
    if relationship.from_entity_type not in {ENTITY_TYPE_WILDCARD, expected_from}:
        raise OperationValidationError(
            f"{prefix} relationship source type is incompatible: "
            f"{relationship.name!r} cannot start at {expected_from!r}"
        )
    if relationship.to_entity_type not in {ENTITY_TYPE_WILDCARD, expected_to}:
        raise OperationValidationError(
            f"{prefix} relationship target type is incompatible: "
            f"{relationship.name!r} cannot end at {expected_to!r}"
        )


def _validate_list_parameters(
    effect: dict[str, Any], *, parameter_schema: dict[str, Any], prefix: str
) -> None:
    """A ``param_all:`` ref must read a parameter the operation declares as an array.

    A typo or a single-id parameter would otherwise only fail when someone runs
    the action.
    """
    declared = parameter_schema.get("properties") if isinstance(parameter_schema, dict) else None
    refs = [effect.get(field) for field in ENTITY_REF_FIELDS]
    refs.extend(effect.get("exclude_refs") or [])
    for ref in refs:
        if not (isinstance(ref, str) and ref.startswith("param_all:")):
            continue
        name = ref.split(":", 1)[1]
        spec = declared.get(name) if isinstance(declared, dict) else None
        if not isinstance(spec, dict):
            raise OperationValidationError(
                f"{prefix} ref {ref!r} reads parameter {name!r}, which parameter_schema does "
                "not declare; declare it as an array of entity ids"
            )
        if spec.get("type") != "array":
            raise OperationValidationError(
                f"{prefix} ref {ref!r} reads parameter {name!r}, which must be declared with "
                '"type": "array" (of entity ids)'
            )


def _validate_excluded_refs(effect: dict[str, Any], created_refs: set[str]) -> None:
    for ref in effect.get("exclude_refs") or []:
        _validate_entity_ref(ref, created_refs, allow_target=True, allow_multi=True)


def _validate_entity_ref(
    raw_ref: Any, created_refs: set[str], *, allow_target: bool, allow_multi: bool = False
) -> None:
    ref = str(raw_ref or "target")
    if allow_target and ref == "target":
        return
    if ref.startswith("param:") and ref.split(":", 1)[1]:
        return
    if ref.startswith("entity:"):
        _uuid_from_value(ref.split(":", 1)[1], f"entity ref {ref!r}")
        return
    if is_multi_ref(ref) and not allow_multi:
        raise OperationValidationError(
            f"entity ref {ref!r} names several records, and this field takes one; use "
            "linked:<relationship> or param:<parameter>"
        )
    if ref.startswith("param_all:") and ref.split(":", 1)[1]:
        return
    if ref.startswith("created:") and ref.split(":", 1)[1] in created_refs:
        return
    if ref.startswith("linked:") and ref.split(":", 1)[1]:
        return
    if ref.startswith("linked_all:") and ref.split(":", 1)[1]:
        # Fans an update_entity_state out to every entity linked to the target
        # via the relationship (e.g. mark every drafted_to recipient contacted).
        return
    if ref.startswith("target_property_entity:") and ref.split(":", 1)[1]:
        return
    if ref.startswith("created:"):
        raise OperationValidationError(
            f"entity ref {ref!r} names no record an earlier create_entity effect gives that ref"
        )
    raise OperationValidationError(f"entity ref {ref!r} is not available; use {ENTITY_REF_FORMS}")


def _optional_ref(value: Any) -> str | None:
    if value in (None, ""):
        return None
    ref = str(value)
    _validate_type_name(ref)
    return ref


def _required_type_name(value: Any, field_name: str) -> str:
    name = str(value or "")
    try:
        _validate_type_name(name)
    except OperationValidationError as exc:
        raise OperationValidationError(f"{field_name} must be a snake_case identifier") from exc
    return name


def _validate_type_name(value: str) -> None:
    if not value or len(value) > 64 or not value.replace("_", "").isalnum():
        raise OperationValidationError("type names must be non-empty snake_case identifiers")
