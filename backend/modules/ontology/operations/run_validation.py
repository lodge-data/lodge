"""Shape/policy validation helpers for operation type + run definitions.

Shared by :mod:`backend.modules.ontology.operations.service` (run lifecycle)
and :mod:`backend.modules.ontology.operations.operation_types` (type
create/update), so this module has no dependency on either.
"""

from __future__ import annotations

import re
from typing import Any

import jsonschema
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.projects.members import PROJECT_ROLES
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.operations.object_state import (
    active_entity_type_for_entity,
    state_names,
)
from backend.modules.ontology.operations.policy import (
    ALLOWED_REVIEW_DECISIONS,
    BLOCKED_TARGET_PROPERTIES_POLICY_KEY,
    DECISION_REQUEST_REVISION,
    REQUIRED_ROLE_POLICY_KEY,
    REQUIRED_TARGET_PROPERTIES_POLICY_KEY,
    REVIEW_DECISIONS_POLICY_KEY,
    REVISION_STATE_POLICY_KEY,
    declared_revision_state_from_policy,
)


def _validate_target(
    session: Session,
    operation_type: OntologyOperationTypeDefinition,
    target: Entity,
) -> EntityTypeDefinition:
    """Check the run's target and return its active type."""
    if (
        target.project_id != operation_type.project_id
        or target.tenant_id != operation_type.tenant_id
    ):
        raise OperationValidationError("operation target is outside operation type scope")
    if target.entity_type != operation_type.target_entity_type:
        raise OperationValidationError(
            f"operation target must be {operation_type.target_entity_type!r}"
        )
    entity_type = active_entity_type_for_entity(session, target)
    if entity_type is None:
        raise OperationValidationError("operation target must be a record of an active type")
    if entity_type.stratum != STRATUM_OPERATIONAL and names_target_states(operation_type):
        # Authoring refuses this; an action saved before that check still may not run.
        raise OperationValidationError(
            f"this action requires or sets a state, and {entity_type.name!r} is a world "
            "type with no states; edit the action to drop its states"
        )
    return entity_type


def names_target_states(operation_type: OntologyOperationTypeDefinition) -> bool:
    """Whether the action requires or sets a state of its target."""
    return bool(operation_type.allowed_source_states or operation_type.resulting_state)


def _validate_operation_states_against_entity_type(
    entity_type: EntityTypeDefinition,
    *,
    allowed_source_states: list[str],
    resulting_state: str | None,
) -> None:
    names = state_names(entity_type)
    if not bool((entity_type.operational_config or {}).get("enabled")):
        raise OperationValidationError(
            f"target entity type {entity_type.name!r} is not operational - set "
            "operational_config.enabled=true (with initial_state and states) "
            "on the type definition to enable it"
        )
    if not names:
        raise OperationValidationError(
            f"target entity type {entity_type.name!r} has no operational states "
            "- define operational_config.states (list of {name, display_name}) "
            "and initial_state on the type definition"
        )
    unknown_allowed = sorted(set(allowed_source_states) - names)
    if unknown_allowed:
        raise OperationValidationError(
            "allowed_source_states must reference declared operational states: "
            + ", ".join(unknown_allowed)
        )
    if resulting_state and resulting_state not in names:
        raise OperationValidationError(
            "resulting_state must reference a declared operational state"
        )


def _validate_type_name(value: str) -> None:
    if not value or len(value) > 64 or not value.replace("_", "").isalnum():
        raise OperationValidationError("type names must be non-empty snake_case identifiers")


def _validate_parameter_schema(schema: dict[str, Any]) -> None:
    if schema and schema.get("type") != "object":
        raise OperationValidationError("parameter_schema must be a JSON schema object")
    try:
        jsonschema.Draft7Validator.check_schema(schema or {"type": "object"})
    except jsonschema.SchemaError as exc:
        raise OperationValidationError(f"invalid parameter schema: {exc.message}") from exc
    from backend.core.connectors.providers.slack.forms import validate_slack_form

    try:
        validate_slack_form(schema)
    except ValueError as exc:
        raise OperationValidationError(str(exc)) from exc


#: How many schema problems one refusal lists. Enough to fix a whole report in
#: one pass; the count of the rest is still given.
_MAX_LISTED_PROBLEMS = 25
#: A value echoed back in a problem longer than this is cut, so one long quote
#: cannot push the other problems out of view.
_MAX_ECHOED_CHARS = 80
_REQUIRED_MESSAGE = re.compile(r"^'(?P<name>.+)' is a required property$")
_LENGTH_VALIDATORS = frozenset({"pattern", "maxLength", "minLength"})


def _validate_parameters(schema: dict[str, Any], parameters: dict[str, Any]) -> None:
    """Refuse parameters that do not satisfy ``schema``, listing EVERY problem.

    ``jsonschema.validate`` raises only the first violation. A caller fixing a
    60-item report then saw one problem per attempt, with no field path, and
    an agent gave up after a few rounds of "fixed that, here is the next one".
    """
    problems = parameter_problems(schema, parameters)
    if not problems:
        return
    if len(problems) == 1:
        raise OperationValidationError(f"invalid operation parameters: {problems[0]}")
    listed = problems[:_MAX_LISTED_PROBLEMS]
    text = "; ".join(f"({index}) {problem}" for index, problem in enumerate(listed, start=1))
    if len(problems) > len(listed):
        text += (
            f"; and {len(problems) - len(listed)} more not listed here, which the next "
            "check reports once these are fixed"
        )
    raise OperationValidationError(
        f"invalid operation parameters, {len(problems)} problems: {text}"
    )


def parameter_problems(schema: dict[str, Any] | None, parameters: Any) -> list[str]:
    """Every way ``parameters`` violates ``schema``, each naming its field path."""
    validator = jsonschema.Draft7Validator(schema or {"type": "object"})
    return [_describe_problem(error) for error in validator.iter_errors(parameters)]


def _describe_problem(error: jsonschema.ValidationError) -> str:
    path = _field_path(error.absolute_path)
    if error.validator == "required":
        return _describe_missing(error, path)
    message = _shorten_echoed_value(error.message, error.instance)
    if error.validator in _LENGTH_VALIDATORS and isinstance(error.instance, str):
        # A word or length limit is written as a regex; the count is what the
        # writer needs to see how far over it the value is.
        message += (
            f" (the value has {len(error.instance.split())} words, "
            f"{len(error.instance)} characters)"
        )
    description = error.schema.get("description") if isinstance(error.schema, dict) else None
    if isinstance(description, str) and description.strip():
        message += f"; expected: {description.strip()}"
    return f"{path}: {message}" if path else message


def _describe_missing(error: jsonschema.ValidationError, path: str) -> str:
    match = _REQUIRED_MESSAGE.match(error.message)
    if match is None:
        return f"{path}: {error.message}" if path else error.message
    name = match.group("name")
    field = f"{path}.{name}" if path else name
    properties = error.schema.get("properties") if isinstance(error.schema, dict) else None
    declared = properties.get(name) if isinstance(properties, dict) else None
    text = f"{field} is missing; it is required"
    if isinstance(declared, dict):
        types = declared.get("type")
        allowed = types if isinstance(types, list) else [types] if types else []
        if "null" in allowed:
            text += " even when it has no value, so give it as null in that case"
        if isinstance(declared.get("description"), str) and declared["description"].strip():
            text += f"; expected: {declared['description'].strip()}"
    return text


def _field_path(path: Any) -> str:
    text = ""
    for part in path:
        text += f"[{part}]" if isinstance(part, int) else (f".{part}" if text else str(part))
    return text


def _shorten_echoed_value(message: str, instance: Any) -> str:
    echoed = repr(instance)
    if len(echoed) <= _MAX_ECHOED_CHARS or echoed not in message:
        return message
    if isinstance(instance, str):
        return message.replace(echoed, repr(instance[: _MAX_ECHOED_CHARS - 20] + "..."))
    return message.replace(echoed, "this value")


def _validate_approval_policy(policy: dict[str, Any]) -> None:
    required_role = policy.get(REQUIRED_ROLE_POLICY_KEY)
    if required_role is not None and str(required_role) not in PROJECT_ROLES:
        raise OperationValidationError("approval_policy.required_role is invalid")
    for key in (BLOCKED_TARGET_PROPERTIES_POLICY_KEY, REQUIRED_TARGET_PROPERTIES_POLICY_KEY):
        if key in policy and not isinstance(policy[key], list):
            raise OperationValidationError(f"approval_policy.{key} must be a list")
        for value in policy.get(key) or []:
            if not isinstance(value, str) or not value:
                raise OperationValidationError(
                    f"approval_policy.{key} entries must be non-empty strings"
                )
    _validate_review_decisions_format(policy)


def _validate_review_decisions_format(policy: dict[str, Any]) -> None:
    """Shape validation for the reviewer-decision declarations. State-existence
    for request_revision is checked separately (needs the entity type)."""
    raw_decisions = policy.get(REVIEW_DECISIONS_POLICY_KEY)
    if raw_decisions is not None:
        if not isinstance(raw_decisions, list) or not raw_decisions:
            raise OperationValidationError(
                "approval_policy.review_decisions must be a non-empty list"
            )
        for value in raw_decisions:
            if value not in ALLOWED_REVIEW_DECISIONS:
                raise OperationValidationError(
                    "approval_policy.review_decisions entries must be one of "
                    + ", ".join(ALLOWED_REVIEW_DECISIONS)
                )
    revision = policy.get(REVISION_STATE_POLICY_KEY)
    if revision is not None and (not isinstance(revision, str) or not revision):
        raise OperationValidationError("approval_policy.revision_state must be a non-empty string")


def _validate_review_decisions_against_entity_type(
    entity_type: EntityTypeDefinition,
    *,
    approval_policy: dict[str, Any],
) -> None:
    """Reject a definition that opts into request_revision without a valid
    state to send the target back to. Mirrors the design: request_revision is
    only allowed if the target type declares its resulting-revision state."""
    policy = approval_policy or {}
    raw_decisions = policy.get(REVIEW_DECISIONS_POLICY_KEY)
    decisions = raw_decisions if isinstance(raw_decisions, list) else []
    if DECISION_REQUEST_REVISION not in decisions:
        return
    revision = declared_revision_state_from_policy(policy)
    if revision not in state_names(entity_type):
        raise OperationValidationError(
            "approval_policy.review_decisions includes request_revision but its "
            f"revision_state {revision!r} is not a declared state on "
            f"{entity_type.name!r}"
        )


def _string_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [item for item in value if isinstance(item, str) and item]


def merge_operation_parameters(
    operation_type: Any,
    current: dict[str, Any],
    values: dict[str, Any],
    *,
    readonly_error: str = "parameter {name!r} is read-only and cannot be edited",
) -> tuple[dict[str, Any], list[str]]:
    """Merge ``values`` onto ``current`` and validate the RESULT.

    Validating the merged mapping rather than the incoming fragment is the
    point: a fragment can satisfy the schema alone while contradicting a value
    already on the run, and the effects read the merged mapping.

    ``parameter_is_readonly`` also refuses a name the schema does not declare,
    so this is simultaneously the gate that keeps a caller inside the
    operation's declared parameter surface.

    Returns the merged mapping and the names whose value actually changed.
    """

    from backend.modules.ontology.operations.editable_surface import parameter_is_readonly

    properties = (operation_type.parameter_schema or {}).get("properties") or {}
    changed: list[str] = []
    for name, value in (values or {}).items():
        if name in current and current[name] == value:
            continue
        if parameter_is_readonly(operation_type, name):
            raise OperationValidationError(readonly_error.format(name=name))
        _check_nested_readonly(properties.get(name), current.get(name), value, name, readonly_error)
        changed.append(name)
    merged = {**current, **(values or {})}
    _validate_parameters(operation_type.parameter_schema, merged)
    return merged, sorted(changed)


def _check_nested_readonly(schema: Any, before: Any, after: Any, path: str, error: str) -> None:
    if not isinstance(schema, dict):
        return
    if (schema.get("readOnly") is True or schema.get("readonly") is True) and before != after:
        raise OperationValidationError(error.format(name=path))
    if type(before) is not type(after) and _contains_readonly(schema):
        raise OperationValidationError(error.format(name=path))
    properties = schema.get("properties")
    if isinstance(properties, dict) and isinstance(before, dict) and isinstance(after, dict):
        for name, child in properties.items():
            _check_nested_readonly(
                child, before.get(name), after.get(name), f"{path}.{name}", error
            )
    items = schema.get("items")
    if isinstance(items, dict) and isinstance(before, list) and isinstance(after, list):
        if len(before) != len(after) and _contains_readonly(items):
            raise OperationValidationError(error.format(name=path))
        for index, (old_item, new_item) in enumerate(zip(before, after)):
            _check_nested_readonly(items, old_item, new_item, f"{path}[{index}]", error)


def _contains_readonly(schema: Any) -> bool:
    if not isinstance(schema, dict):
        return False
    if schema.get("readOnly") is True or schema.get("readonly") is True:
        return True
    properties = schema.get("properties")
    return (
        isinstance(properties, dict)
        and any(_contains_readonly(child) for child in properties.values())
    ) or _contains_readonly(schema.get("items"))
