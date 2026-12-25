"""Agent actions for operational rules.

Rules are authored where the operations they invoke are defined, so a rule and
its operation type never drift into separate places.

``simulate`` is contractually read-only and stays that way by construction: it
runs the evaluator's planning path, which returns the bound parameters and
returns *before* the effect stage. There is no rollback, because there is
nothing to roll back.
"""

from __future__ import annotations

import uuid
from typing import Any

from sqlmodel import col, select

from backend.core.agent.agent_disclosure import (
    agent_hidden_ids,
    agent_withheld_fields,
    without_fields,
)
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import (
    DEFAULT_RULE_SEVERITY,
    RULE_EFFECT_KINDS,
    RULE_SEVERITIES,
    OperationalRule,
    OperationalRuleFiring,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.rules.authorship import (
    OperationalRuleValidationError,
    validate_parameter_bindings,
    validate_rule_for_enable,
    validate_trigger,
)
from backend.modules.ontology.rules.authorship import (
    set_rule_enabled as set_rule_enabled_state,
)
from backend.modules.ontology.rules.conditions import validate_condition


def _rule_payload(rule: OperationalRule) -> dict[str, Any]:
    return {
        "id": str(rule.id),
        "name": rule.name,
        "description": rule.description,
        "entity_type": rule.entity_type,
        "trigger_kind": rule.trigger_kind,
        "trigger_config": rule.trigger_config,
        "condition": rule.condition,
        "effect_kind": rule.effect_kind,
        "operation_type_id": str(rule.operation_type_id),
        "parameter_bindings": rule.parameter_bindings,
        "enabled": rule.enabled,
        "severity": rule.severity,
        "timezone_name": rule.timezone_name,
        "next_fire_at": rule.next_fire_at.isoformat() if rule.next_fire_at else None,
        "project_branch_id": str(rule.project_branch_id) if rule.project_branch_id else None,
    }


def _firing_payload(firing: OperationalRuleFiring) -> dict[str, Any]:
    return {
        "id": str(firing.id),
        "rule_id": str(firing.rule_id),
        "entity_id": str(firing.entity_id) if firing.entity_id else None,
        "occurrence_key": firing.occurrence_key,
        "status": firing.status,
        "operation_run_id": (str(firing.operation_run_id) if firing.operation_run_id else None),
        "error": firing.error,
        "created_at": firing.created_at.isoformat() if firing.created_at else None,
    }


def _validate_trigger(trigger_kind: str, trigger_config: dict[str, Any]) -> str | None:
    try:
        validate_trigger(trigger_kind, trigger_config)
    except OperationalRuleValidationError as exc:
        return str(exc)
    return None


def create_rule(self: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Author a rule. Disabled on creation, deliberately."""
    from backend.core.agent.provenance import provenance_marker

    trigger_kind = str(tool_input.get("trigger_kind") or "")
    trigger_config = dict(tool_input.get("trigger_config") or {})
    problem = _validate_trigger(trigger_kind, trigger_config)
    if problem:
        return {"ok": False, "error": problem}
    try:
        validate_condition(dict(tool_input.get("condition") or {}))
        validate_parameter_bindings(dict(tool_input.get("parameter_bindings") or {}))
    except ValueError as exc:
        return {"ok": False, "error": str(exc)}

    effect_kind = str(tool_input.get("effect_kind") or "propose_operation")
    if effect_kind not in RULE_EFFECT_KINDS:
        return {"ok": False, "error": f"effect_kind must be one of {', '.join(RULE_EFFECT_KINDS)}"}

    name = str(tool_input.get("name") or "").strip()
    if not name:
        return {"ok": False, "error": "name is required"}

    # Rejected at authoring time rather than at the database CHECK, so the
    # author gets the three words back instead of an integrity error.
    severity = str(tool_input.get("severity") or DEFAULT_RULE_SEVERITY)
    if severity not in RULE_SEVERITIES:
        return {"ok": False, "error": f"severity must be one of {', '.join(RULE_SEVERITIES)}"}

    with self._session_factory() as session:
        self._require_write_access(session, required_capability="ontology.workspace.administer")
        project = self._project(session)
        try:
            operation_type_id = uuid.UUID(str(tool_input.get("operation_type_id")))
        except (TypeError, ValueError):
            return {"ok": False, "error": "operation_type_id must be a UUID"}
        operation_type = session.get(OntologyOperationTypeDefinition, operation_type_id)
        if operation_type is None or operation_type.project_id != project.id:
            return {"ok": False, "error": "operation type not found in this project"}

        entity_type = str(tool_input.get("entity_type") or operation_type.target_entity_type)
        if entity_type != operation_type.target_entity_type:
            return {
                "ok": False,
                "error": (
                    f"rule targets {entity_type!r} but the operation type acts on "
                    f"{operation_type.target_entity_type!r}"
                ),
            }

        rule = OperationalRule(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            description=str(tool_input.get("description") or "") or None,
            entity_type=entity_type,
            trigger_kind=trigger_kind,
            trigger_config=trigger_config,
            condition=dict(tool_input.get("condition") or {}),
            effect_kind=effect_kind,
            operation_type_id=operation_type.id,
            parameter_bindings=dict(tool_input.get("parameter_bindings") or {}),
            severity=severity,
            # Off until someone turns it on. A rule that starts firing the
            # moment it is written gives its author no chance to simulate it.
            enabled=False,
            timezone_name=str(trigger_config.get("timezone") or "UTC"),
            created_by=self._user_id,
        )
        session.add(rule)
        session.flush()
        # Anchored on the workspace, like every other authoring action here.
        # A rule is not itself a registered asset and lineage needs real
        # endpoints, so the rule is named in the payload instead.
        workspace = self._anchor_workspace(session, tool_input)
        recorded = self._record_workspace_action(
            session,
            workspace,
            action="create_operational_rule",
            extra={
                "rule_id": str(rule.id),
                "trigger_kind": trigger_kind,
                "operation_type_id": str(operation_type.id),
            },
        )
        session.commit()
        session.refresh(rule)
        return provenance_marker(
            {"ok": True, "rule": _rule_payload(rule)}, records=1 if recorded else 0
        )


def set_rule_enabled(self: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Turn a rule on or off. The only switch; there is no second one."""
    from backend.core.agent.provenance import provenance_marker

    enabled = bool(tool_input.get("enabled"))
    with self._session_factory() as session:
        self._require_write_access(session, required_capability="ontology.workspace.administer")
        project = self._project(session)
        rule = _load_rule(session, tool_input, project.id)
        if rule is None:
            return {"ok": False, "error": "rule not found"}
        if enabled:
            try:
                validate_rule_for_enable(session, rule)
            except ValueError as exc:
                return {"ok": False, "error": str(exc)}
        set_rule_enabled_state(rule, enabled)
        session.add(rule)
        workspace = self._anchor_workspace(session, tool_input)
        recorded = self._record_workspace_action(
            session,
            workspace,
            action="set_operational_rule_enabled",
            extra={"rule_id": str(rule.id), "enabled": enabled},
        )
        session.commit()
        session.refresh(rule)
        return provenance_marker(
            {"ok": True, "rule": _rule_payload(rule)}, records=1 if recorded else 0
        )


def list_rules(self: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Rules in this project, with recent firings when one is named."""
    with self._session_factory() as session:
        self._require_write_access(session, required_capability="ontology.workspace.read")
        project = self._project(session)
        statement = (
            select(OperationalRule)
            .where(col(OperationalRule.project_id) == project.id)
            .where(col(OperationalRule.archived_at).is_(None))
            .order_by(col(OperationalRule.created_at).desc())
            .limit(200)
        )
        rules = list(session.exec(statement).all())
        payload: dict[str, Any] = {
            "ok": True,
            "rules": [_rule_payload(rule) for rule in rules],
        }
        rule = _load_rule(session, tool_input, project.id) if tool_input.get("rule_id") else None
        if rule is not None:
            firings = list(
                session.exec(
                    select(OperationalRuleFiring)
                    .where(col(OperationalRuleFiring.rule_id) == rule.id)
                    .order_by(col(OperationalRuleFiring.created_at).desc())
                    .limit(50)
                ).all()
            )
            # A firing names its object and may quote it in its error, so
            # firings of objects withheld from agents are left out.
            withheld = agent_hidden_ids(
                session,
                project.id,
                AssetKind.ENTITY,
                {firing.entity_id for firing in firings if firing.entity_id},
            )
            payload["firings"] = [
                _firing_payload(firing) for firing in firings if firing.entity_id not in withheld
            ]
        return payload


def simulate_rule(self: Any, tool_input: dict[str, Any]) -> dict[str, Any]:
    """What the rule would propose for one object, writing nothing.

    Runs the evaluator's planning path, which binds parameters and returns
    before the effect stage. No operation run, firing row, domain event,
    notification, progress row, or cursor movement -- not rolled back
    afterwards, never created.
    """
    from backend.modules.ontology.rules.evaluate import evaluate_rule

    with self._session_factory() as session:
        # A simulation is a read; requiring admin for it would push operators
        # toward enabling a rule to find out what it does.
        self._require_write_access(session, required_capability="ontology.workspace.read")
        project = self._project(session)
        rule = _load_rule(session, tool_input, project.id)
        if rule is None:
            return {"ok": False, "error": "rule not found"}
        try:
            entity_id = uuid.UUID(str(tool_input.get("entity_id")))
        except (TypeError, ValueError):
            return {"ok": False, "error": "entity_id must be a UUID"}
        entity = session.get(Entity, entity_id)
        if (
            entity is None
            or entity.project_id != project.id
            or agent_hidden_ids(session, project.id, AssetKind.ENTITY, [entity.id])
        ):
            return {"ok": False, "error": "entity not found in this project"}
        if entity.entity_type != rule.entity_type:
            return {
                "ok": False,
                "error": (
                    f"rule targets {rule.entity_type!r}; that entity is {entity.entity_type!r}"
                ),
            }
        withheld = agent_withheld_fields(session, project.id, AssetKind.ENTITY, [entity.id])
        result = evaluate_rule(
            session,
            rule=rule,
            entity=_agent_view_of(entity, withheld.get(entity.id, frozenset())),
            occurrence_key="simulate",
            event_payload=dict(tool_input.get("event_payload") or {}),
            dry_run=True,
        )
        # Nothing was written, so nothing needs committing. Rolling back keeps
        # the session clean for the next caller regardless.
        session.rollback()
        return {
            "ok": True,
            "would_propose": result.planned_parameters is not None,
            "operation_type_id": str(rule.operation_type_id),
            "parameters": result.planned_parameters,
            "reason": result.reason,
        }


def _agent_view_of(entity: Entity, withheld: frozenset[str]) -> Entity:
    """A detached copy without the fields the agent may not disclose.

    The simulation reports bound parameters and whether the condition holds,
    so it evaluates only values the agent may see. The copy is never added to
    the session, so nothing about it can be written.
    """
    if not withheld:
        return entity
    return Entity.model_validate(
        {**entity.model_dump(), "properties": without_fields(entity.properties, withheld)}
    )


def _load_rule(session: Any, tool_input: dict[str, Any], project_id: uuid.UUID) -> Any:
    try:
        rule_id = uuid.UUID(str(tool_input.get("rule_id")))
    except (TypeError, ValueError):
        return None
    rule = session.get(OperationalRule, rule_id)
    if rule is None or rule.project_id != project_id:
        return None
    return rule


__all__ = ["create_rule", "list_rules", "set_rule_enabled", "simulate_rule"]
