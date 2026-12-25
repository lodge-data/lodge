"""Operation effects cannot replace protected inputs with missing-value defaults."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.errors import OperationValidationError
from backend.modules.ontology.record_rendering import render_entity
from backend.tests.integration.access.test_operation_runs_access import _as, _protect_property
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_operation
from backend.tests.unit.operations.test_operation_numeric_adjustments import _ranking, _ranking_type

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("kind", ["adjust_target_numeric_properties", "update_target_properties"])
def test_effect_reads_protected_inputs_as_approver_and_never_defaults_to_zero(
    db_session: Session, project: Project, admin_user: User, member: User, kind: str
) -> None:
    _ranking_type(db_session, project)
    target = _ranking(db_session, project)
    keys = define_dimension(db_session, project, "effect_access", ["cleared"])
    _protect_property(db_session, keys, target, "upvotes", "cleared")
    if kind == "adjust_target_numeric_properties":
        effect = {"kind": kind, "adjustments": {"upvotes": {"value": 1}}}
        expected = 5
    else:
        effect = {"kind": kind, "properties": {"score": {"target_property": "upvotes"}}}
        expected = 4
    operation = create_operation_type(
        db_session,
        project=project,
        name=f"effect_{uuid.uuid4().hex}",
        display_name="Update ranking",
        target_entity_type="athlete_ranking",
        approval_policy={"requires_approval": True},
        execution_adapter="noop",
        effect_schema={"version": 1, "effects": [effect]},
        actor_id=admin_user.id,
    )
    with _as(project, admin_user) as executor:
        grant_principal(db_session, keys, executor, "cleared")
        run = create_operation_run(
            db_session,
            operation_type=operation,
            target_entity=target,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        run.status, run.approved_by = "approved", member.id
        db_session.flush()
        with pytest.raises(OperationValidationError, match="values you can't read"):
            execute_operation_run(
                db_session,
                run=run,
                actor_id=admin_user.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
            )
        # The failed effect never updates the stored protected input.
        assert render_entity(db_session, target)["properties"]["upvotes"] == 4
    with _as(project, member) as approver:
        grant_principal(db_session, keys, approver, "cleared")
    run.status = "approved"
    db_session.flush()
    with _as(project, admin_user):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )
        props = render_entity(db_session, target)["properties"]
    assert props["upvotes" if kind == "adjust_target_numeric_properties" else "score"] == expected


def test_effect_target_write_requirement_uses_approver_not_executor(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    _ranking_type(db_session, project)
    target = _ranking(db_session, project)
    keys = define_dimension(db_session, project, "effect_write", ["writers"])
    restrict_operation(db_session, keys, "entity", target.id, "write", "writers")
    operation = create_operation_type(
        db_session,
        project=project,
        name="writer_approval",
        display_name="Write approval",
        target_entity_type="athlete_ranking",
        approval_policy={"requires_approval": True},
        execution_adapter="noop",
        effect_schema={
            "version": 1,
            "effects": [
                {"kind": "update_target_properties", "properties": {"score": {"value": 99}}}
            ],
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    run.status, run.approved_by = "approved", member.id
    db_session.flush()
    with _as(project, admin_user) as executor:
        grant_principal(db_session, keys, executor, "writers")
        with pytest.raises(PermissionError):
            execute_operation_run(
                db_session,
                run=run,
                actor_id=admin_user.id,
                caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
            )
        assert render_entity(db_session, target)["properties"]["score"] == 2


def test_series_visibility_is_per_property_for_live_and_cached_values(
    db_session: Session, project: Project, member: User
) -> None:
    from datetime import datetime, timezone

    from sqlalchemy import text

    from backend.models.knowledge.entities import Entity
    from backend.models.knowledge.entity_timeseries_observations import EntityTimeSeriesObservation
    from backend.modules.ontology.timeseries.visibility import visible_timeseries_properties

    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name="Series",
    )
    db_session.add(target)
    db_session.flush()
    for field, value in (("public_price", 5), ("private_salary", 700)):
        db_session.add(
            EntityTimeSeriesObservation(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=target.id,
                property_name=field,
                value=value,
                value_type="number",
                observed_at=datetime.now(timezone.utc),
                deduplication_key=field,
                evidence="Recorded",
            )
        )
    db_session.flush()
    keys = define_dimension(db_session, project, "series_access", ["staff"])
    _protect_property(db_session, keys, target, "private_salary", "staff")
    with _as(project, member) as principal:
        rows = (
            db_session.execute(
                text(
                    "SELECT property_name FROM entity_timeseries_observations WHERE entity_id=:id"
                ),
                {"id": target.id},
            )
            .scalars()
            .all()
        )
        assert rows == ["public_price"]
        cached = visible_timeseries_properties(
            db_session,
            entities=[target],
            properties={target.id: {"public_price": 5, "private_salary": 700}},
        )
        assert cached[target.id] == {"public_price": 5}
        grant_principal(db_session, keys, principal, "staff")
        rows = set(
            db_session.execute(
                text(
                    "SELECT property_name FROM entity_timeseries_observations WHERE entity_id=:id"
                ),
                {"id": target.id},
            ).scalars()
        )
        assert rows == {"public_price", "private_salary"}


def test_operation_worker_restores_the_approver_even_when_another_person_executes(
    db_session: Session, project: Project, admin_user: User, member: User
) -> None:
    from sqlalchemy import text

    from backend.models.knowledge.ontology_operation_executions import OntologyOperationExecution

    _ranking_type(db_session, project)
    target = _ranking(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="worker_identity",
        display_name="Worker identity",
        target_entity_type="athlete_ranking",
        approval_policy={"requires_approval": True},
        execution_adapter="noop",
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=target,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    run.approved_by, run.executed_by = member.id, admin_user.id
    execution = OntologyOperationExecution(
        tenant_id=project.tenant_id,
        project_id=project.id,
        operation_run_id=run.id,
        adapter="agent_task",
        status="queued",
        stage="queued",
    )
    db_session.add(execution)
    db_session.flush()
    restored = db_session.execute(
        text(
            "SELECT principal_kind,principal_id,tenant_id FROM "
            "lodge_worker_principal('run_ontology_operation_execution',:id)"
        ),
        {"id": execution.id},
    ).one()
    assert tuple(restored) == ("user", str(member.id), project.tenant_id)


def test_related_entity_identity_is_not_matched_against_an_absent_protected_value(
    db_session: Session, project: Project, member: User
) -> None:
    from types import SimpleNamespace

    from backend.models.knowledge.entities import Entity
    from backend.modules.ontology.operations.effects_related_lookup import _entity_by_identity

    existing = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="contact",
        canonical_name="Contact",
        properties={"email": "person@example.test"},
    )
    db_session.add(existing)
    db_session.flush()
    existing_id = existing.id
    keys = define_dimension(db_session, project, "identity_access", ["staff"])
    _protect_property(db_session, keys, existing, "email", "staff")
    run = SimpleNamespace(project_id=project.id, tenant_id=project.tenant_id)
    with _as(project, member) as principal:
        with pytest.raises(OperationValidationError, match="identity input includes"):
            _entity_by_identity(
                db_session,
                run=run,
                entity_type="contact",
                identity_property="email",
                identity="person@example.test",
            )
        grant_principal(db_session, keys, principal, "staff")
        match = _entity_by_identity(
            db_session,
            run=run,
            entity_type="contact",
            identity_property="email",
            identity="person@example.test",
        )
        assert match is not None and match.id == existing_id


@pytest.mark.parametrize("source", ["condition", "binding"])
def test_rules_never_treat_protected_condition_or_parameter_inputs_as_absent(
    db_session: Session, project: Project, admin_user: User, source: str
) -> None:
    from backend.modules.ontology.rules.evaluate import evaluate_rule
    from backend.tests.unit.operations.test_operational_rules_core import _rule, _seed

    entity = _seed(db_session, project)
    rule = _rule(db_session, project, admin_user)
    rule.condition = {"property": "owner", "op": "not_exists"} if source == "condition" else {}
    keys = define_dimension(db_session, project, "rule-input", ["staff"])
    db_session.flush()
    _protect_property(db_session, keys, entity, "owner", "staff")
    db_session.flush()
    refused = evaluate_rule(
        db_session, rule=rule, entity=entity, occurrence_key="one", dry_run=True
    )
    assert not refused.fired and "values you can't read" in refused.reason
    with _as(project, admin_user) as principal:
        grant_principal(db_session, keys, principal, "staff")
    cleared = evaluate_rule(
        db_session, rule=rule, entity=entity, occurrence_key="one", dry_run=True
    )
    if source == "condition":
        assert cleared.reason == "condition does not hold"
    else:
        assert cleared.reason == "dry run" and cleared.planned_parameters == {"assignee": "ops"}
