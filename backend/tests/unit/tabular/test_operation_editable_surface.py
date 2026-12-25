"""Reviewer-editable surface + declared review decisions for operation runs."""

from __future__ import annotations

from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import (
    OntologyObjectState,
    OntologyOperationEvent,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.operations import (
    OperationValidationError,
    create_operation_run,
    create_operation_type,
    derive_editable_surface,
    request_operation_run_revision,
    update_operation_run_parameters,
    update_operation_run_target_properties,
)
from backend.modules.ontology.operations.policy import review_decisions
from backend.modules.ontology.operations.run_validation import merge_operation_parameters


@pytest.mark.parametrize("marker", ["readonly", "readOnly"])
def test_readonly_target_bindings_validate_and_stay_readonly(marker: str) -> None:
    from backend.modules.ontology.operations.editable_surface import editable_target_properties
    from backend.modules.ontology.operations.effect_shapes import validate_effect_shape

    effect = {
        "version": 1,
        "effects": [
            {
                "kind": "update_target_properties",
                "properties": {"echo": {"target_property": "secret", marker: True}},
            }
        ],
    }
    validate_effect_shape(effect)
    assert editable_target_properties(SimpleNamespace(effect_schema=effect)) == {"secret": True}
    effect["effects"][0]["properties"]["echo"][marker] = "yes"
    with pytest.raises(OperationValidationError, match="read-only markers must be boolean"):
        validate_effect_shape(effect)


# An effect schema that reads the draft's subject/body/recipient_email (all
# operator-editable) plus a computed provider_message_id that must stay
# readonly - a field the operator must never hand-edit.
_EFFECT_SCHEMA = {
    "version": 1,
    "effects": [
        {
            "kind": "update_target_properties",
            "properties": {
                "sent_subject": {"target_property": "subject"},
                "sent_body": {"target_property": "body"},
                "sent_to": {"target_property": "recipient_email"},
                "echo_id": {"target_property": "provider_message_id", "readonly": True},
            },
        }
    ],
}

_PARAMETER_SCHEMA = {
    "type": "object",
    "properties": {
        "cc": {"type": "string", "title": "Cc"},
        "provider_message_id": {"type": "string", "readonly": True},
    },
}


def _draft_type(session: Session, project: Project, *, with_revision: bool = True) -> None:
    states = [{"name": "drafted", "display_name": "Drafted"}]
    if with_revision:
        states.append({"name": "needs_revision", "display_name": "Needs revision"})
    states.append({"name": "sent", "display_name": "Sent"})
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="email_draft",
            display_name="Email draft",
            stratum="operational",
            operational_config={
                "enabled": True,
                "initial_state": "drafted",
                "states": states,
            },
        )
    )
    session.commit()


def _draft(session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="email_draft",
        canonical_name="Welcome email",
        properties={
            "subject": "Hello",
            "body": "Welcome aboard.",
            "recipient_email": "person@example.com",
            "provider_message_id": "msg-original",
        },
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _send_op(session: Session, project: Project, admin_user, **overrides):
    kwargs = dict(
        project=project,
        name="send_approved_email",
        display_name="Send approved email",
        target_entity_type="email_draft",
        parameter_schema=_PARAMETER_SCHEMA,
        allowed_source_states=["drafted"],
        resulting_state="sent",
        approval_policy={
            "requires_approval": True,
            "required_role": "editor",
            "review_decisions": ["approve", "reject", "request_revision"],
        },
        execution_adapter="noop",
        effect_schema=_EFFECT_SCHEMA,
        actor_id=admin_user.id,
    )
    kwargs.update(overrides)
    return create_operation_type(session, **kwargs)


def test_review_decisions_default_is_approve_reject(
    db_session: Session, project: Project, admin_user
) -> None:
    _draft_type(db_session, project)
    op = _send_op(
        db_session,
        project,
        admin_user,
        approval_policy={"requires_approval": True, "required_role": "editor"},
    )
    assert review_decisions(op) == ["approve", "reject"]


def test_request_revision_requires_a_declared_revision_state(
    db_session: Session, project: Project, admin_user
) -> None:
    # No needs_revision state on the target type -> the definition is rejected.
    _draft_type(db_session, project, with_revision=False)
    with pytest.raises(OperationValidationError, match="request_revision"):
        _send_op(db_session, project, admin_user)


def test_request_revision_accepts_a_declared_revision_state(
    db_session: Session, project: Project, admin_user
) -> None:
    _draft_type(db_session, project, with_revision=True)
    op = _send_op(db_session, project, admin_user)
    assert review_decisions(op) == ["approve", "reject", "request_revision"]


def test_editable_surface_is_params_union_target_refs_minus_readonly(
    db_session: Session, project: Project, admin_user
) -> None:
    _draft_type(db_session, project)
    op = _send_op(db_session, project, admin_user)
    draft = _draft(db_session, project)
    run = create_operation_run(
        db_session,
        operation_type=op,
        target_entity=draft,
        parameters={"cc": "cc@example.com"},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    surface = derive_editable_surface(
        op, run, draft, rendered_properties=dict(draft.properties or {}), values_withheld=False
    )

    params = {field.name: field for field in surface.parameters}
    assert params["cc"].readonly is False
    assert params["cc"].value == "cc@example.com"
    assert params["provider_message_id"].readonly is True

    # Every effect-referenced target property is surfaced; only the computed
    # provider_message_id is readonly. (Order follows the stored jsonb, which
    # Postgres normalizes, so we assert on membership + flags, not sequence.)
    target = {field.name: field for field in surface.target_properties}
    assert set(target) == {"subject", "body", "recipient_email", "provider_message_id"}
    assert target["subject"].readonly is False
    assert target["subject"].value == "Hello"
    assert target["body"].readonly is False
    assert target["recipient_email"].readonly is False
    assert target["provider_message_id"].readonly is True


def test_update_parameters_persists_and_rejects_readonly(
    db_session: Session, project: Project, admin_user
) -> None:
    _draft_type(db_session, project)
    op = _send_op(db_session, project, admin_user)
    draft = _draft(db_session, project)
    run = create_operation_run(
        db_session,
        operation_type=op,
        target_entity=draft,
        parameters={"cc": "cc@example.com"},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    update_operation_run_parameters(
        db_session,
        run=run,
        parameters={"cc": "new-cc@example.com"},
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    assert run.parameters["cc"] == "new-cc@example.com"

    with pytest.raises(OperationValidationError, match="read-only"):
        update_operation_run_parameters(
            db_session,
            run=run,
            parameters={"provider_message_id": "operator-typed"},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )


def test_nested_readonly_status_cannot_be_changed_in_a_pending_run() -> None:
    operation_type = SimpleNamespace(
        parameter_schema={
            "type": "object",
            "properties": {
                "requests": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {
                            "name": {"type": "string"},
                            "status": {"type": "string", "readOnly": True},
                            "rationale": {"type": "string"},
                        },
                    },
                }
            },
        }
    )
    current = {"requests": [{"name": "Source 40", "status": "open", "rationale": "Shortage"}]}
    revised = {"requests": [{**current["requests"][0], "rationale": "Updated evidence"}]}
    merged, changed = merge_operation_parameters(operation_type, current, revised)
    assert merged == revised
    assert changed == ["requests"]

    for invalid in (
        {"requests": [{**current["requests"][0], "status": "cancelled"}]},
        {"requests": []},
        {"requests": [{"name": "Replacement", "rationale": "New"}]},
    ):
        with pytest.raises(OperationValidationError, match="read-only"):
            merge_operation_parameters(operation_type, current, invalid)


def test_update_target_properties_only_effect_referenced_props(
    db_session: Session, project: Project, admin_user
) -> None:
    _draft_type(db_session, project)
    op = _send_op(db_session, project, admin_user)
    draft = _draft(db_session, project)
    run = create_operation_run(
        db_session,
        operation_type=op,
        target_entity=draft,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    # The target edit is checked as the caller's own write access.
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        update_operation_run_target_properties(
            db_session,
            run=run,
            properties={"subject": "Revised subject"},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
    db_session.refresh(draft)
    assert draft.properties["subject"] == "Revised subject"

    # A property the effects never reference is not editable.
    with pytest.raises(OperationValidationError, match="not editable"):
        update_operation_run_target_properties(
            db_session,
            run=run,
            properties={"city": "Madison"},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )

    # The computed, readonly target reference is refused.
    with pytest.raises(OperationValidationError, match="read-only"):
        update_operation_run_target_properties(
            db_session,
            run=run,
            properties={"provider_message_id": "operator-typed"},
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )


def test_request_revision_moves_state_and_terminates_run(
    db_session: Session, project: Project, admin_user
) -> None:
    _draft_type(db_session, project)
    op = _send_op(db_session, project, admin_user)
    draft = _draft(db_session, project)
    run = create_operation_run(
        db_session,
        operation_type=op,
        target_entity=draft,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    assert run.status == "pending_approval"

    request_operation_run_revision(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    assert run.status == "cancelled"
    state = db_session.exec(
        select(OntologyObjectState).where(OntologyObjectState.entity_id == draft.id)
    ).one()
    assert state.state == "needs_revision"
    assert state.updated_by_operation_run_id == run.id
    kinds = [
        event.kind
        for event in db_session.exec(
            select(OntologyOperationEvent).where(OntologyOperationEvent.operation_run_id == run.id)
        ).all()
    ]
    assert kinds[-1] == "revision_requested"


def test_request_revision_rejected_when_not_declared(
    db_session: Session, project: Project, admin_user
) -> None:
    _draft_type(db_session, project)
    op = _send_op(
        db_session,
        project,
        admin_user,
        approval_policy={
            "requires_approval": True,
            "required_role": "editor",
            "review_decisions": ["approve", "reject"],
        },
    )
    draft = _draft(db_session, project)
    run = create_operation_run(
        db_session,
        operation_type=op,
        target_entity=draft,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    with pytest.raises(OperationValidationError, match="request_revision"):
        request_operation_run_revision(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
