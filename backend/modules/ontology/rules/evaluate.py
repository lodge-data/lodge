"""Evaluate one rule against one object.

Per object, one operation, no batch. That is the whole difference from the
managed-pipeline path this replaces: a pipeline proposes for N targets and
then parks the entire run until every one of them is decided, so approving 9
of 10 advances nothing. A rule-created run has no pipeline run attached, so
there is no gate, and one object's pending approval is invisible to the next.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from sqlmodel import Session, col, select

from backend.core.authz.resolver import resolve_project_authz
from backend.core.connectors.security.requirements import ConnectionRequired
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.models.access.users import User
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.ontology_operations import OntologyOperationTypeDefinition
from backend.models.knowledge.operational_rules import (
    OperationalRule,
    OperationalRuleFiring,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations.errors import (
    OperationPolicyError,
    OperationValidationError,
)
from backend.modules.ontology.operations.protected_values import effect_properties
from backend.modules.ontology.rules.conditions import condition_holds
from backend.modules.ontology.rules.record_inputs import LinkMissing, record_input


#: What the rule proposed, and whether it got that far.
@dataclass(frozen=True)
class RuleEvaluation:
    fired: bool
    reason: str
    operation_run_id: uuid.UUID | None = None
    firing_id: uuid.UUID | None = None
    planned_parameters: dict[str, Any] | None = None


def already_claimed(session: Session, *, rule: OperationalRule, occurrence_key: str) -> bool:
    """Whether this occurrence has been claimed before.

    A cheap pre-check. The unique constraint is the real guarantee -- two
    dispatchers racing the same occurrence both pass this and one loses at
    flush -- but checking first keeps the common redelivery case from
    generating a constraint violation per event.
    """
    existing = session.exec(
        select(OperationalRuleFiring.id)
        .where(OperationalRuleFiring.rule_id == rule.id)
        .where(OperationalRuleFiring.occurrence_key == occurrence_key)
    ).first()
    return existing is not None


def bind_parameters(
    session: Session,
    rule: OperationalRule,
    entity: Entity,
    properties: dict[str, Any],
    *,
    event_payload: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Resolve the rule's parameter bindings against this object.

    A literal, a property of the object, a field of the event that woke the
    rule, the object's own ID or name, or a value from an object linked to it.
    """
    resolved: dict[str, Any] = {}
    payload = dict(event_payload or {})
    for name, binding in (rule.parameter_bindings or {}).items():
        if not isinstance(binding, dict):
            resolved[name] = binding
            continue
        if "literal" in binding:
            resolved[name] = binding["literal"]
        elif "property" in binding:
            resolved[name] = properties.get(str(binding["property"]))
        elif "event" in binding:
            resolved[name] = payload.get(str(binding["event"]))
        elif "record" in binding or "linked" in binding:
            resolved[name] = record_input(session, entity, binding)
        else:
            raise OperationValidationError(
                f"parameter binding {name!r} must name a literal, property, event field, "
                "record field, or linked object"
            )
    return resolved


def evaluate_rule(
    session: Session,
    *,
    rule: OperationalRule,
    entity: Entity,
    occurrence_key: str,
    event_payload: dict[str, Any] | None = None,
    actor_id: uuid.UUID | None = None,
    dry_run: bool = False,
) -> RuleEvaluation:
    """Evaluate as the accountable person on a governed runtime connection.

    Scheduler inputs are committed records. Its independent transaction commits
    each occurrence before the sweep advances its cursor; request evaluations
    share the caller's transaction, including uncommitted inputs.
    """
    from backend.modules.managed_pipelines.ontology_operation_runtime import _actor_reader

    actor = actor_id or rule.created_by
    project = session.get(Project, rule.project_id)
    if actor is None or project is None:
        return RuleEvaluation(fired=False, reason="Reassign this rule's owner before running it")
    with _actor_reader(session, project, actor) as reader:
        user = reader.get(User, actor)
        authz = (
            resolve_project_authz(reader, project.id, actor) if user and user.is_active else None
        )
        if authz is None:
            return RuleEvaluation(
                fired=False, reason="Reassign this rule's owner before running it"
            )
        current_rule = reader.get(OperationalRule, rule.id) if reader is not session else rule
        current_entity = reader.get(Entity, entity.id) if reader is not session else entity
        if current_rule is None or current_entity is None:
            return RuleEvaluation(fired=False, reason="Rule input is not available to its owner")
        result = _evaluate_rule(
            reader,
            rule=current_rule,
            entity=current_entity,
            occurrence_key=occurrence_key,
            event_payload=event_payload,
            actor_id=actor,
            dry_run=dry_run,
            caller_capabilities=authz.capabilities,
        )
        if reader is not session:
            reader.commit()
        return result


def _evaluate_rule(
    session: Session,
    *,
    rule: OperationalRule,
    entity: Entity,
    occurrence_key: str,
    event_payload: dict[str, Any] | None = None,
    actor_id: uuid.UUID | None = None,
    dry_run: bool = False,
    caller_capabilities: frozenset[str],
) -> RuleEvaluation:
    """Fire ``rule`` for ``entity``, once per occurrence.

    The firing claim and the operation run are created in the **same
    transaction**. Claiming first and creating the run afterwards would mean a
    worker that died in between consumed the occurrence and lost the work,
    with nothing to show that it had ever been asked for.

    ``dry_run`` returns what the rule *would* propose without touching
    anything: no operation run, no firing row, no event, no notification. It
    exits before the effect stage rather than rolling back after it, so there
    is no window in which a side effect exists.
    """
    if not dry_run and already_claimed(session, rule=rule, occurrence_key=occurrence_key):
        return RuleEvaluation(fired=False, reason="occurrence already claimed")

    operation_type = session.get(OntologyOperationTypeDefinition, rule.operation_type_id)
    if operation_type is None or operation_type.status != "active":
        return RuleEvaluation(fired=False, reason="operation type is unavailable")
    # The condition was stored and shown to authors but never checked, so
    # every rule on a trigger fired together: a receipt read in full was sent
    # to the submitter as unreadable before it could be coded.
    selected = (
        {str(rule.condition["property"])} if (rule.condition or {}).get("property") else set()
    )
    selected.update(
        str(binding["property"])
        for binding in (rule.parameter_bindings or {}).values()
        if isinstance(binding, dict) and "property" in binding
    )
    try:
        properties = effect_properties(session, entity, selected)
    except OperationValidationError as exc:
        return RuleEvaluation(fired=False, reason=str(exc))
    if not condition_holds(rule.condition or {}, properties, timezone_name=rule.timezone_name):
        return RuleEvaluation(fired=False, reason="condition does not hold")

    try:
        parameters = bind_parameters(session, rule, entity, properties, event_payload=event_payload)
    except (LinkMissing, OperationValidationError) as exc:
        return RuleEvaluation(fired=False, reason=str(exc))
    if dry_run:
        # The planning half only. The effect stage is never entered, which is
        # what makes simulate contractually read-only rather than merely
        # rolled back.
        return RuleEvaluation(fired=False, reason="dry run", planned_parameters=parameters)

    from backend.modules.ontology.operations import create_operation_run

    firing = OperationalRuleFiring(
        tenant_id=rule.tenant_id,
        project_id=rule.project_id,
        rule_id=rule.id,
        entity_id=entity.id,
        occurrence_key=occurrence_key,
        project_branch_id=current_project_branch_id(),
    )
    session.add(firing)
    try:
        run = create_operation_run(
            session,
            operation_type=operation_type,
            target_entity=entity,
            parameters=parameters,
            actor_id=actor_id or rule.created_by,
            proposed_by_kind="operational_rule",
            caller_capabilities=caller_capabilities,
            rationale=f"operational rule {rule.name!r}",
            origin_api_key_ids=rule.origin_api_key_ids,
        )
    except (OperationValidationError, OperationPolicyError, ConnectionRequired) as exc:
        # The occurrence is still consumed, with the reason on the row. Leaving
        # it unclaimed would re-fire the same rejected proposal on every sweep
        # forever; recording it means the operator can see what was refused.
        firing.status = "skipped"
        firing.error = (
            "Connect an account before running this rule."
            if isinstance(exc, ConnectionRequired)
            else str(exc)
        )
        session.add(firing)
        _announce_firing(session, rule=rule, entity=entity, firing=firing)
        return RuleEvaluation(fired=False, reason=firing.error, firing_id=firing.id)

    firing.operation_run_id = run.id
    if rule.effect_kind == "execute_operation" and run.status == "approved":
        # Only a run the operation's own policy already approved. A rule that
        # asks to execute never outranks ``requires_approval``: that run stays
        # pending for a reviewer exactly as a proposing rule's would.
        from backend.modules.ontology.operations import execute_operation_run

        try:
            execute_operation_run(
                session,
                run=run,
                actor_id=actor_id or rule.created_by,
                caller_capabilities=caller_capabilities,
            )
        except Exception as exc:
            # Execution rolled its effects back to a savepoint and recorded
            # the failure on the run. The occurrence stays consumed so the
            # sweep does not re-run a failing operation every two minutes.
            firing.status = "failed"
            firing.error = (
                "Connect an account before running this rule."
                if isinstance(exc, ConnectionRequired)
                else str(exc)
            )
    session.add(firing)
    _announce_firing(session, rule=rule, entity=entity, firing=firing)
    return RuleEvaluation(
        fired=True,
        reason="fired",
        operation_run_id=run.id,
        firing_id=firing.id,
        planned_parameters=parameters,
    )


def _announce_firing(
    session: Session,
    *,
    rule: OperationalRule,
    entity: Entity,
    firing: OperationalRuleFiring,
) -> None:
    """Persist one invalidation source in the firing transaction.

    The public live stream never exposes this payload; it maps the verb to a
    coarse ``incidents`` topic and makes clients refetch the policy-filtered
    alert read. The ids remain here for durable audit and causal diagnosis.
    """

    from backend.modules.events.bus import build_domain_event, publish_and_persist

    publish_and_persist(
        session,
        build_domain_event(
            verb="ontology.rule.fired",
            actor_id=rule.created_by,
            asset_kind="entity",
            asset_id=entity.id,
            project_id=rule.project_id,
            tenant_id=rule.tenant_id,
            payload={
                "firing_id": str(firing.id),
                "rule_id": str(rule.id),
                "entity_id": str(entity.id),
                "entity_type": entity.entity_type,
                "trigger_kind": rule.trigger_kind,
                "status": firing.status,
                "operation_run_id": (
                    str(firing.operation_run_id) if firing.operation_run_id is not None else None
                ),
            },
        ),
    )


def rules_for_trigger(
    session: Session,
    *,
    project_id: uuid.UUID,
    trigger_kind: str,
    entity_type: str | None = None,
) -> list[OperationalRule]:
    """Enabled rules of one trigger kind, optionally narrowed to a type."""
    statement = (
        select(OperationalRule)
        .where(col(OperationalRule.project_id) == project_id)
        .where(col(OperationalRule.trigger_kind) == trigger_kind)
        .where(col(OperationalRule.enabled).is_(True))
        .where(col(OperationalRule.archived_at).is_(None))
    )
    if entity_type is not None:
        statement = statement.where(col(OperationalRule.entity_type) == entity_type)
    return list(session.exec(statement).all())


__all__ = [
    "RuleEvaluation",
    "already_claimed",
    "bind_parameters",
    "evaluate_rule",
    "rules_for_trigger",
]
