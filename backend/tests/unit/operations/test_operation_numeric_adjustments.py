"""Validated parameter bindings and server-side numeric operation effects."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OperationValidationError,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)

pytestmark = pytest.mark.unit


def _ranking_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="athlete_ranking",
            display_name="Athlete Ranking",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "active",
                "states": [{"name": "active", "display_name": "Active"}],
            },
        )
    )
    session.commit()


def _ranking(session: Session, project: Project) -> Entity:
    ranking = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="athlete_ranking",
        canonical_name="Athlete A ranking",
        properties={"upvotes": 4, "downvotes": 2, "score": 2},
        source_locator={"kind": "ranking_test"},
    )
    session.add(ranking)
    session.commit()
    session.refresh(ranking)
    return ranking


@pytest.mark.parametrize(
    "selector",
    [
        {"$parameter": "upvotes"},
        "{{parameters.upvotes}}",
    ],
)
def test_operation_definition_rejects_unsupported_parameter_binding_syntax(
    db_session: Session,
    project: Project,
    admin_user,
    selector,
) -> None:
    _ranking_type(db_session, project)

    with pytest.raises(OperationValidationError, match="parameter"):
        create_operation_type(
            db_session,
            project=project,
            name="broken_vote",
            display_name="Broken vote",
            target_entity_type="athlete_ranking",
            parameter_schema={
                "type": "object",
                "properties": {"upvotes": {"type": "integer"}},
            },
            approval_policy={"requires_approval": False, "allow_auto_execute": True},
            execution_adapter="noop",
            effect_schema={
                "version": 1,
                "effects": [
                    {
                        "kind": "update_target_properties",
                        "properties": {"upvotes": selector},
                    }
                ],
            },
            actor_id=admin_user.id,
        )


def test_numeric_adjustment_applies_fixed_server_side_vote_delta(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _ranking_type(db_session, project)
    ranking = _ranking(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="upvote_athlete",
        display_name="Upvote athlete",
        target_entity_type="athlete_ranking",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "adjust_target_numeric_properties",
                    "adjustments": {
                        "upvotes": {"value": 1},
                        "score": {"value": 1},
                    },
                }
            ],
        },
        actor_id=admin_user.id,
    )

    for _ in range(2):
        run = create_operation_run(
            db_session,
            operation_type=operation_type,
            target_entity=ranking,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
        db_session.commit()
        db_session.refresh(ranking)

    assert ranking.properties == {"upvotes": 6, "downvotes": 2, "score": 4}
    assert run.result["graph_effects"]["applied"] == [
        {
            "kind": "adjust_target_numeric_properties",
            "entity_id": str(ranking.id),
            "adjustments": {"upvotes": 1, "score": 1},
            "properties": {"upvotes": 6, "score": 4},
        }
    ]


def test_numeric_adjustment_resolves_parameter_delta_and_rejects_non_numeric_target(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _ranking_type(db_session, project)
    ranking = _ranking(db_session, project)
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="adjust_athlete_score",
        display_name="Adjust athlete score",
        target_entity_type="athlete_ranking",
        parameter_schema={
            "type": "object",
            "properties": {"score_delta": {"type": "number"}},
            "required": ["score_delta"],
        },
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="noop",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "adjust_target_numeric_properties",
                    "adjustments": {"score": {"parameter": "score_delta"}},
                }
            ],
        },
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=ranking,
        parameters={"score_delta": -1.5},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()
    db_session.refresh(ranking)
    assert ranking.properties["score"] == 0.5

    ranking.properties = {**ranking.properties, "score": "invalid"}
    db_session.add(ranking)
    db_session.commit()
    invalid_run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=ranking,
        parameters={"score_delta": 1},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    with pytest.raises(OperationValidationError, match="must be numeric"):
        execute_operation_run(
            db_session,
            run=invalid_run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )


def test_legacy_invalid_effect_fails_before_adapter_or_state_change(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    from backend.modules.ontology.operations import run_execution

    _ranking_type(db_session, project)
    ranking = _ranking(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="legacy_bad",
        display_name="Legacy bad",
        target_entity_type="athlete_ranking",
        execution_adapter="noop",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        actor_id=admin_user.id,
    )
    operation.effect_schema = {"set_properties": {"score": 100}}
    db_session.add(operation)
    db_session.flush()
    run = create_operation_run(
        db_session,
        operation_type=operation,
        target_entity=ranking,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    # Function adapters run before effects, so this also proves the preflight
    # itself, rather than effect execution, blocks the adapter.
    operation.execution_adapter = "function"
    db_session.add(operation)
    db_session.flush()
    monkeypatch.setattr(run_execution, "pin_function_source", lambda *a, **kw: None)
    called = []
    monkeypatch.setattr(run_execution, "execute_adapter", lambda *a, **kw: called.append(True))
    with pytest.raises(OperationValidationError, match="unknown keys"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
    assert run.status == "failed"
    assert not called
    db_session.refresh(ranking)
    assert ranking.properties["score"] == 2
