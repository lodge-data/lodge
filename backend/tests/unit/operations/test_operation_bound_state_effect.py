"""A function-backed operation sets its target's state from its own output."""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.automation import Function
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import (
    STRATUM_OPERATIONAL,
    EntityTypeDefinition,
)
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyObjectStateTransition,
    OntologyOperationRun,
    OntologyOperationTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)
from backend.modules.ontology.operations.errors import OperationValidationError

ADMIN = BUILTIN_ROLE_CAPABILITIES["admin"]
SIGNED_FIELDS = {"signed_run_hash": "hash-1", "signed_by": "reviewer@example.com"}

WITHDRAW_EFFECTS = [
    {"kind": "update_target_properties", "properties": {"run_hash": {"parameter": "run_hash"}}},
    {
        "kind": "update_entity",
        "state": {"parameter": "next_state"},
        "properties": {
            "signed_run_hash": {"value": None},
            "signed_by": {"value": None},
            "signature_withdrawn_reason": {"parameter": "withdrawal_reason"},
        },
    },
]
NULLABLE_OUTPUTS = {
    "type": "object",
    "properties": {
        "run_hash": {"type": "string"},
        "next_state": {"type": ["string", "null"]},
        "withdrawal_reason": {"type": ["string", "null"]},
    },
}


def _seed(session: Session, project: Project, *, terminal_signed: bool = False):
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="decision_episode",
            display_name="Decision episode",
            stratum=STRATUM_OPERATIONAL,
            operational_config={
                "enabled": True,
                "initial_state": "signed",
                "states": [
                    {"name": "awaiting_signature", "display_name": "Awaiting signature"},
                    {"name": "signed", "display_name": "Signed", "terminal": terminal_signed},
                ],
            },
        )
    )
    episode = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="decision_episode",
        canonical_name="Vehicle trade decision",
        properties={"run_hash": "hash-1", **SIGNED_FIELDS},
    )
    function = Function(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Run evaluation",
        source_code='def main(context):\n    return {"outputs": []}\n',
    )
    session.add_all([episode, function])
    session.flush()
    return episode, function


def _operation(
    session: Session,
    project: Project,
    function: Function,
    admin_user,
    *,
    name: str = "run_evaluation",
    effects: list[dict[str, Any]] = WITHDRAW_EFFECTS,
    allowed_source_states: list[str] | None = None,
) -> OntologyOperationTypeDefinition:
    return create_operation_type(
        session,
        project=project,
        name=name,
        display_name="Run evaluation",
        target_entity_type="decision_episode",
        parameter_schema=NULLABLE_OUTPUTS,
        allowed_source_states=allowed_source_states,
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="function",
        adapter_config={
            "function_id": str(function.id),
            "output_parameters": ["run_hash", "next_state", "withdrawal_reason"],
        },
        effect_schema={"version": 1, "effects": effects},
        actor_id=admin_user.id,
    )


def _run(
    session: Session,
    operation: OntologyOperationTypeDefinition,
    episode: Entity,
    admin_user,
    monkeypatch,
    outputs: dict[str, Any],
) -> OntologyOperationRun:
    monkeypatch.setattr(
        "backend.modules.managed_pipelines.function_runtime.preview_function_source",
        lambda *_args, **_kwargs: {"outputs": [], "operation_parameters": outputs},
    )
    run = create_operation_run(
        session,
        operation_type=operation,
        target_entity=episode,
        parameters={},
        actor_id=admin_user.id,
        caller_capabilities=ADMIN,
    )
    execute_operation_run(session, run=run, actor_id=admin_user.id, caller_capabilities=ADMIN)
    session.flush()
    return run


def _state(session: Session, episode: Entity) -> str:
    return session.exec(
        select(OntologyObjectState.state).where(OntologyObjectState.entity_id == episode.id)
    ).one()


def _transitions(session: Session, episode: Entity) -> list[OntologyObjectStateTransition]:
    return list(
        session.exec(
            select(OntologyObjectStateTransition)
            .where(OntologyObjectStateTransition.entity_id == episode.id)
            .where(col(OntologyObjectStateTransition.from_state).is_not(None))
        ).all()
    )


def _changed_hash_outputs() -> dict[str, Any]:
    return {
        "run_hash": "hash-2",
        "next_state": "awaiting_signature",
        "withdrawal_reason": "evaluated inputs changed since signature",
    }


def test_bound_state_withdraws_signature_with_audit(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed(db_session, project)
    operation = _operation(db_session, project, function, admin_user)

    run = _run(db_session, operation, episode, admin_user, monkeypatch, _changed_hash_outputs())

    assert run.status == "succeeded"
    assert _state(db_session, episode) == "awaiting_signature"
    db_session.refresh(episode)
    assert episode.properties["run_hash"] == "hash-2"
    assert episode.properties["signed_run_hash"] is None
    assert episode.properties["signed_by"] is None
    assert (
        episode.properties["signature_withdrawn_reason"]
        == "evaluated inputs changed since signature"
    )
    applied = run.result["graph_effects"]["applied"][1]
    assert applied["state"] == "awaiting_signature"
    (transition,) = _transitions(db_session, episode)
    assert (transition.from_state, transition.to_state) == ("signed", "awaiting_signature")
    assert transition.operation_run_id == run.id
    assert transition.actor_kind == "operation"
    event = db_session.get(DomainEvent, transition.source_domain_event_id)
    assert event is not None
    assert event.payload["operation_run_id"] == str(run.id)
    assert event.payload["to_state"] == "awaiting_signature"


def test_null_bound_state_skips_the_whole_effect(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed(db_session, project)
    operation = _operation(db_session, project, function, admin_user)

    run = _run(
        db_session,
        operation,
        episode,
        admin_user,
        monkeypatch,
        {"run_hash": "hash-1", "next_state": None, "withdrawal_reason": None},
    )

    assert run.status == "succeeded"
    assert _state(db_session, episode) == "signed"
    db_session.refresh(episode)
    assert {key: episode.properties[key] for key in SIGNED_FIELDS} == SIGNED_FIELDS
    assert "signature_withdrawn_reason" not in episode.properties
    assert run.result["graph_effects"]["applied"][1]["skipped"] is True
    assert _transitions(db_session, episode) == []


def test_unknown_bound_state_fails_run_without_partial_writes(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed(db_session, project)
    operation = _operation(db_session, project, function, admin_user)
    outputs = {**_changed_hash_outputs(), "next_state": "revoked"}

    with pytest.raises(OperationValidationError, match="'revoked' is not a declared state"):
        _run(db_session, operation, episode, admin_user, monkeypatch, outputs)

    run = db_session.exec(
        select(OntologyOperationRun).where(OntologyOperationRun.operation_type_id == operation.id)
    ).one()
    assert run.status == "failed"
    assert _state(db_session, episode) == "signed"
    db_session.refresh(episode)
    # The earlier result write rolled back with the refused state effect.
    assert episode.properties["run_hash"] == "hash-1"
    assert {key: episode.properties[key] for key in SIGNED_FIELDS} == SIGNED_FIELDS
    assert _transitions(db_session, episode) == []


def test_literal_state_effect_is_unchanged(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed(db_session, project)
    operation = _operation(
        db_session,
        project,
        function,
        admin_user,
        effects=[{"kind": "update_entity_state", "state": "awaiting_signature"}],
    )

    run = _run(db_session, operation, episode, admin_user, monkeypatch, _changed_hash_outputs())

    assert run.status == "succeeded"
    assert _state(db_session, episode) == "awaiting_signature"
    (transition,) = _transitions(db_session, episode)
    assert transition.operation_run_id == run.id


@pytest.mark.parametrize("literal", [False, True])
def test_leaving_terminal_state_requires_declared_source_state(
    db_session: Session, project: Project, admin_user, monkeypatch, literal: bool
) -> None:
    episode, function = _seed(db_session, project, terminal_signed=True)
    effects = (
        [{"kind": "update_entity_state", "state": "awaiting_signature"}]
        if literal
        else WITHDRAW_EFFECTS
    )
    undeclared = _operation(db_session, project, function, admin_user, effects=effects)

    with pytest.raises(OperationValidationError, match="terminal state 'signed'"):
        _run(db_session, undeclared, episode, admin_user, monkeypatch, _changed_hash_outputs())
    assert _state(db_session, episode) == "signed"
    db_session.refresh(episode)
    assert episode.properties["run_hash"] == "hash-1"

    declared = _operation(
        db_session,
        project,
        function,
        admin_user,
        name="run_evaluation_on_signed",
        effects=effects,
        allowed_source_states=["signed"],
    )
    run = _run(db_session, declared, episode, admin_user, monkeypatch, _changed_hash_outputs())
    assert run.status == "succeeded"
    assert _state(db_session, episode) == "awaiting_signature"


def test_operation_without_state_change_still_runs_on_terminal_object(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    episode, function = _seed(db_session, project, terminal_signed=True)
    operation = _operation(db_session, project, function, admin_user)

    run = _run(
        db_session,
        operation,
        episode,
        admin_user,
        monkeypatch,
        {"run_hash": "hash-1", "next_state": None, "withdrawal_reason": None},
    )

    assert run.status == "succeeded"
    assert _state(db_session, episode) == "signed"


@pytest.mark.parametrize(
    ("effect", "overrides", "message"),
    [
        (
            {"kind": "update_entity", "state": {"parameter": "next_state", "value": "x"}},
            {},
            "exactly one of",
        ),
        ({"kind": "update_entity", "state": {"output": "next_state"}}, {}, "exactly one of"),
        ({"kind": "update_entity", "state": {"parameter": " "}}, {}, "non-empty string"),
        ({"kind": "update_entity", "state": ["awaiting_signature"]}, {}, "state name or a binding"),
        ({"kind": "update_entity", "state": ""}, {}, "non-empty state name"),
        (
            {
                "kind": "update_entity",
                "entity_ref": "linked:depends_on",
                "state": {"parameter": "next_state"},
            },
            {},
            "only change the target",
        ),
        (
            {"kind": "update_entity", "state": {"parameter": "next_stat"}},
            {},
            "does not declare",
        ),
        (
            {"kind": "update_entity", "state": {"parameter": "next_state"}},
            {"resulting_state": "signed"},
            "resulting_state",
        ),
    ],
)
def test_save_time_rejects_malformed_state_bindings(
    db_session: Session,
    project: Project,
    admin_user,
    effect: dict[str, Any],
    overrides: dict[str, Any],
    message: str,
) -> None:
    _episode, _function = _seed(db_session, project)
    with pytest.raises(OperationValidationError, match=message):
        create_operation_type(
            db_session,
            project=project,
            name="bad_state_binding",
            display_name="Bad state binding",
            target_entity_type="decision_episode",
            parameter_schema=NULLABLE_OUTPUTS,
            effect_schema={"version": 1, "effects": [effect]},
            actor_id=admin_user.id,
            **overrides,
        )


@pytest.mark.parametrize(
    "state",
    [
        {"parameter": "next_state"},
        {"target_property": "requested_state"},
        {"value": "awaiting_signature"},
    ],
)
def test_save_time_accepts_state_bindings(
    db_session: Session, project: Project, admin_user, state: dict[str, str]
) -> None:
    _episode, _function = _seed(db_session, project)
    operation = create_operation_type(
        db_session,
        project=project,
        name="bound_state",
        display_name="Bound state",
        target_entity_type="decision_episode",
        parameter_schema=NULLABLE_OUTPUTS,
        effect_schema={"version": 1, "effects": [{"kind": "update_entity_state", "state": state}]},
        actor_id=admin_user.id,
    )
    assert operation.effect_schema["effects"][0]["state"] == state


def test_stored_bound_state_on_another_entity_is_refused_at_execution(
    db_session: Session, project: Project, admin_user, monkeypatch
) -> None:
    """Defense in depth: a schema that bypassed save-time validation still cannot
    let a function's output move an entity other than the target."""
    episode, function = _seed(db_session, project)
    operation = _operation(db_session, project, function, admin_user)
    operation.effect_schema = {
        "version": 1,
        "effects": [
            {
                "kind": "update_entity_state",
                "entity_ref": f"entity:{episode.id}",
                "state": {"parameter": "next_state"},
            }
        ],
    }
    db_session.add(operation)
    db_session.flush()

    with pytest.raises(OperationValidationError, match="may only change the target"):
        _run(db_session, operation, episode, admin_user, monkeypatch, _changed_hash_outputs())
    assert _state(db_session, episode) == "signed"
