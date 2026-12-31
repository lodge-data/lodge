"""Shared operational-rule validation and authorship."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import (
    DEFAULT_RULE_SEVERITY,
    RULE_EFFECT_KINDS,
    RULE_SEVERITIES,
    RULE_TRIGGER_KINDS,
    OperationalRule,
)
from backend.modules.ontology.rules.conditions import validate_condition
from backend.modules.ontology.rules.record_inputs import binding_problem
from backend.modules.project_branches.copy_on_write import ensure_working_copy

REQUIRED_TRIGGER_CONFIG: dict[str, tuple[str, ...]] = {
    "state_entered": ("state",),
    "state_dwell": ("state", "threshold_seconds"),
    "schedule": ("schedule",),
    "property_changed": (),
    "operation_outcome": (),
    "zone_entered": ("geofence_id",),
    "zone_exited": ("geofence_id",),
    "zone_dwell": ("geofence_id", "threshold_seconds"),
}

_TRIGGER_FIELDS = {
    "state_entered": {"state"},
    "state_dwell": {"state", "threshold_seconds"},
    "schedule": {"schedule", "timezone", "state"},
    "property_changed": {"property"},
    "operation_outcome": {"outcome", "operation_type_id"},
    "zone_entered": {"geofence_id"},
    "zone_exited": {"geofence_id"},
    "zone_dwell": {"geofence_id", "threshold_seconds"},
}

_BINDING_SOURCES = {"literal", "property", "event", "record", "linked"}


class OperationalRuleValidationError(ValueError):
    pass


def validate_trigger(trigger_kind: str, trigger_config: dict[str, Any]) -> None:
    if trigger_kind not in RULE_TRIGGER_KINDS:
        raise OperationalRuleValidationError(
            f"trigger_kind must be one of {', '.join(RULE_TRIGGER_KINDS)}"
        )
    extra = set(trigger_config) - _TRIGGER_FIELDS[trigger_kind] - {"timezone"}
    if extra:
        raise OperationalRuleValidationError(
            f"trigger_config has unknown keys for {trigger_kind!r}: {', '.join(sorted(extra))}"
        )
    if "threshold_seconds" in trigger_config:
        threshold = trigger_config["threshold_seconds"]
        if isinstance(threshold, bool) or not isinstance(threshold, int) or threshold <= 0:
            raise OperationalRuleValidationError("threshold_seconds must be a positive integer")
    try:
        ZoneInfo(str(trigger_config.get("timezone") or "UTC"))
    except (ZoneInfoNotFoundError, ValueError) as exc:
        raise OperationalRuleValidationError("timezone must be a valid IANA timezone") from exc
    missing = [
        key for key in REQUIRED_TRIGGER_CONFIG.get(trigger_kind, ()) if not trigger_config.get(key)
    ]
    if missing:
        raise OperationalRuleValidationError(
            f"trigger_kind {trigger_kind!r} requires trigger_config {', '.join(missing)}"
        )
    if trigger_kind == "schedule":
        from backend.modules.managed_pipelines.cron_schedule import cron_next_fire_at

        try:
            cron_next_fire_at(
                str(trigger_config["schedule"]),
                str(trigger_config.get("timezone") or "UTC"),
                datetime.now(timezone.utc),
            )
        except Exception as exc:
            raise OperationalRuleValidationError(
                f"schedule is not a valid cron expression: {exc}"
            ) from exc


def validate_parameter_bindings(bindings: dict[str, Any]) -> None:
    for name, binding in bindings.items():
        if not isinstance(binding, dict):
            continue  # A scalar is a literal.
        if len(binding) != 1 or not set(binding) <= _BINDING_SOURCES:
            raise OperationalRuleValidationError(
                f"parameter binding {name!r} must contain exactly one of "
                "literal, property, event, record, or linked"
            )
        if "record" in binding or "linked" in binding:
            problem = binding_problem(binding)
            if problem:
                raise OperationalRuleValidationError(f"parameter binding {name!r}: {problem}")
        for key in ("property", "event"):
            if key in binding and (not isinstance(binding[key], str) or not binding[key].strip()):
                raise OperationalRuleValidationError(
                    f"parameter binding {name!r}.{key} must be a non-empty string"
                )


def validate_rule_for_enable(session: Any, rule: OperationalRule) -> None:
    from backend.modules.ontology.operations.effect_shapes import validate_effect_shape

    validate_trigger(rule.trigger_kind, rule.trigger_config or {})
    validate_condition(rule.condition or {})
    validate_parameter_bindings(rule.parameter_bindings or {})
    operation = session.get(OntologyOperationTypeDefinition, rule.operation_type_id)
    if operation is None or operation.project_id != rule.project_id or operation.status != "active":
        raise OperationalRuleValidationError("operation type is unavailable")
    validate_effect_shape(operation.effect_schema or {})


def _next_schedule(rule: OperationalRule, now: datetime | None = None) -> datetime:
    from backend.modules.managed_pipelines.cron_schedule import cron_next_fire_at

    return cron_next_fire_at(
        str((rule.trigger_config or {}).get("schedule")),
        rule.timezone_name,
        now or datetime.now(timezone.utc),
    )


def set_rule_enabled(rule: OperationalRule, enabled: bool) -> None:
    """Do not replay buckets that passed while a rule was disabled."""
    needs_cursor = (
        enabled
        and rule.trigger_kind == "schedule"
        and (not rule.enabled or rule.next_fire_at is None)
    )
    if not enabled or rule.trigger_kind != "schedule":
        rule.next_fire_at = None
    elif needs_cursor:
        rule.next_fire_at = _next_schedule(rule)
    rule.enabled = enabled


def _require_states_for_state_trigger(
    session: Any,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    entity_type: str,
    trigger_kind: str,
    trigger_config: dict[str, Any],
) -> None:
    """A trigger that watches a state needs a type that has states.

    A world type (a part, a vendor, a person) has none, so a rule watching
    one would save and never fire.
    """
    if trigger_kind not in {"state_entered", "state_dwell"} and "state" not in trigger_config:
        return
    from backend.modules.ontology.operations.object_state import (
        active_entity_type_named,
        state_names,
    )

    definition = active_entity_type_named(
        session, tenant_id=tenant_id, project_id=project_id, name=entity_type
    )
    if definition is None or not state_names(definition):
        raise OperationalRuleValidationError(
            f"{entity_type!r} has no states, so a rule cannot watch one; use a "
            "property_changed, schedule (without state) or operation_outcome trigger"
        )


def write_operational_rule(
    session: Any,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    actor_id: uuid.UUID | None,
    values: dict[str, Any],
    rule: OperationalRule | None = None,
) -> OperationalRule:
    operation_type_id = uuid.UUID(str(values.get("operation_type_id")))
    operation_type = session.get(OntologyOperationTypeDefinition, operation_type_id)
    if operation_type is None or operation_type.project_id != project_id:
        raise OperationalRuleValidationError("operation type not found in this project")

    entity_type = str(values.get("entity_type") or operation_type.target_entity_type)
    if entity_type != operation_type.target_entity_type:
        raise OperationalRuleValidationError(
            f"rule targets {entity_type!r} but the operation type acts on "
            f"{operation_type.target_entity_type!r}"
        )
    trigger_kind = str(values.get("trigger_kind") or "")
    trigger_config = dict(values.get("trigger_config") or {})
    validate_trigger(trigger_kind, trigger_config)
    _require_states_for_state_trigger(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        entity_type=entity_type,
        trigger_kind=trigger_kind,
        trigger_config=trigger_config,
    )
    effect_kind = str(values.get("effect_kind") or "propose_operation")
    if effect_kind not in RULE_EFFECT_KINDS:
        raise OperationalRuleValidationError(
            f"effect_kind must be one of {', '.join(RULE_EFFECT_KINDS)}"
        )
    severity = str(values.get("severity") or DEFAULT_RULE_SEVERITY)
    if severity not in RULE_SEVERITIES:
        raise OperationalRuleValidationError(
            f"severity must be one of {', '.join(RULE_SEVERITIES)}"
        )
    name = str(values.get("name") or "").strip()
    if not name:
        raise OperationalRuleValidationError("name is required")

    previous_schedule = (
        (rule.trigger_kind, (rule.trigger_config or {}).get("schedule"), rule.timezone_name)
        if rule is not None
        else None
    )
    if rule is not None:
        # Editing a Main-owned rule from a branch forks it first; assigning the
        # Main row in place is refused by the branch write guard.
        rule = ensure_working_copy(
            session,
            rule,
            resource_kind="operational_rule",
            display_name=rule.name,
            actor_id=actor_id,
        )
    else:
        rule = OperationalRule(
            tenant_id=tenant_id,
            project_id=project_id,
            name=name,
            entity_type=entity_type,
            trigger_kind=trigger_kind,
            operation_type_id=operation_type.id,
            created_by=actor_id,
            enabled=False,
        )
    rule.name = name
    rule.description = str(values.get("description") or "").strip() or None
    rule.entity_type = entity_type
    rule.trigger_kind = trigger_kind
    rule.trigger_config = trigger_config
    condition = dict(values.get("condition") or {})
    try:
        validate_condition(condition)
    except ValueError as exc:
        raise OperationalRuleValidationError(str(exc)) from exc
    rule.condition = condition
    rule.effect_kind = effect_kind
    rule.operation_type_id = operation_type.id
    bindings = dict(values.get("parameter_bindings") or {})
    validate_parameter_bindings(bindings)
    rule.parameter_bindings = bindings
    rule.severity = severity
    rule.timezone_name = str(trigger_config.get("timezone") or "UTC")
    next_schedule = (trigger_kind, trigger_config.get("schedule"), rule.timezone_name)
    if not rule.enabled or trigger_kind != "schedule":
        rule.next_fire_at = None
    elif previous_schedule != next_schedule or rule.next_fire_at is None:
        rule.next_fire_at = _next_schedule(rule)
    session.add(rule)
    session.flush()
    return rule


__all__ = [
    "set_rule_enabled",
    "OperationalRuleValidationError",
    "REQUIRED_TRIGGER_CONFIG",
    "validate_trigger",
    "write_operational_rule",
]
