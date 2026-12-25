"""One governed email to MULTIPLE recipients that marks the parish contacted.

The parish-outreach deliverable extends the existing ``send_approved_email``
governed operation:

* the ``email_draft`` carries a ``recipients`` JSON list (name/email/role); the
  ``email`` adapter sends ONE email with every address in ``To`` (falling back
  to the single ``recipient_email`` for backward compatibility, failing loudly
  when neither yields an address);
* the operation's ``update_entity_state`` effect moves the target parish/org to
  ``contacted`` via a ``target_property_entity:target_parish`` ref;
* the reviewer-editable surface exposes ``recipients`` so the operator edits the
  recipient list before approving.
"""

from __future__ import annotations

import uuid
from typing import Any

import httpx
import pytest
from sqlmodel import Session, select

import backend.modules.communications.email_sender as email_sender
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyObjectState
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.ontology.operations import (
    OperationValidationError,
    create_operation_run,
    create_operation_type,
    derive_editable_surface,
    execute_operation_run,
)
from backend.modules.ontology.operations.effect_validation import validate_effect_schema
from backend.modules.ontology.operations.effects import (
    _EffectContext,
    _resolve_entity_ref,
    _resolve_entity_refs,
)

pytestmark = pytest.mark.unit

_THREE_RECIPIENTS = [
    {"name": "Fr. Quennell", "email": "priest@example.org", "role": "priest"},
    {"name": "Jane Doe", "email": "principal@stmary.org", "role": "principal"},
    {"name": "Sam Lee", "email": "faith@stmary.org", "role": "faith_coordinator"},
]

# The send stamps a send-audit onto the draft (which also makes recipients /
# recipient_email / recipient_name / subject / body editable in review), moves
# the parish named by the draft's `target_parish` property to contacted, and
# marks EVERY recipient person the draft was `drafted_to` contacted (so a person
# tied to several parishes is never emailed twice). Mirrors the shipped
# DESIRED_EFFECT_SCHEMA in backend.scripts.integrations.multi_recipient_outreach_operation.
_EFFECT_SCHEMA = {
    "version": 1,
    "effects": [
        {
            "kind": "update_target_properties",
            "properties": {
                "sent_recipients": {"target_property": "recipients"},
                "sent_recipient_email": {"target_property": "recipient_email"},
                "sent_recipient_name": {"target_property": "recipient_name"},
                "sent_subject": {"target_property": "subject"},
                "sent_body": {"target_property": "body"},
            },
        },
        {
            "kind": "update_entity_state",
            "entity_ref": "target_property_entity:target_parish",
            "state": "contacted",
        },
        {
            "kind": "update_entity_state",
            "entity_ref": "linked_all:drafted_to",
            "state": "contacted",
        },
    ],
}


class _FakeResend:
    """Stand-in for the httpx module inside the email sender."""

    HTTPError = httpx.HTTPError

    def __init__(self) -> None:
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, *, json: Any, headers: dict[str, str], timeout: float):
        self.calls.append({"url": url, "json": json})
        return httpx.Response(200, json={"id": "resend-message-1"})


@pytest.fixture(autouse=True)
def _execute_as_project_owner(db_session: Session, project: Project, admin_user):
    """Runs execute as the person running them: canonical writes are checked
    for the transaction's principal, in the project's tenant."""
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(admin_user.id))),
    ):
        yield


@pytest.fixture
def fake_resend(monkeypatch: pytest.MonkeyPatch) -> _FakeResend:
    fake = _FakeResend()
    monkeypatch.setattr(email_sender, "httpx", fake)
    return fake


def _org_type(session: Session, project: Project) -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="organization",
            display_name="Organization",
            stratum="operational",
            operational_config={
                "enabled": True,
                "initial_state": "not_contacted",
                "states": [
                    {"name": "not_contacted", "display_name": "Not contacted"},
                    {"name": "contacted", "display_name": "Contacted"},
                ],
            },
        )
    )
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
                "states": [
                    {"name": "drafted", "display_name": "Drafted"},
                    {"name": "needs_revision", "display_name": "Needs revision"},
                    {"name": "sent", "display_name": "Sent"},
                ],
            },
        )
    )
    session.commit()


def _person_type(session: Session, project: Project) -> None:
    """Register the ``person`` type with a ``contacted`` operational state.

    Recipients marked by ``linked_all:drafted_to`` are ``person`` entities, so
    the target state must be declared on that type or ``validate_entity_state``
    rejects the effect. Kept out of ``_org_type`` so the definition-script test's
    ``types_declaring_contacted`` assertion stays scoped to ``organization``.
    """
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person",
            stratum="operational",
            operational_config={
                "enabled": True,
                "initial_state": "not_contacted",
                "states": [
                    {"name": "not_contacted", "display_name": "Not contacted"},
                    {"name": "contacted", "display_name": "Contacted"},
                ],
            },
        )
    )
    session.commit()


def _person(
    session: Session,
    project: Project,
    name: str,
    *,
    project_branch_id: uuid.UUID | None = None,
) -> Entity:
    person = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="person",
        canonical_name=name,
        properties={},
        project_branch_id=project_branch_id,
    )
    session.add(person)
    session.commit()
    session.refresh(person)
    return person


def _drafted_to(session: Session, project: Project, draft: Entity, person: Entity) -> None:
    session.add(
        EntityRelationship(
            tenant_id=project.tenant_id,
            project_id=project.id,
            from_entity_id=draft.id,
            to_entity_id=person.id,
            relationship_type="drafted_to",
            properties={},
        )
    )
    session.commit()


def _person_states(session: Session, person: Entity) -> list[OntologyObjectState]:
    return list(
        session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == person.id)
        ).all()
    )


def _live_state(session: Session, project: Project, entity: Entity, state: str) -> None:
    session.add(
        OntologyObjectState(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=entity.id,
            entity_type=entity.entity_type,
            state=state,
            state_context={},
        )
    )
    session.commit()


def _org(
    session: Session, project: Project, *, project_branch_id: uuid.UUID | None = None
) -> Entity:
    org = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="St Mary Parish",
        properties={},
        project_branch_id=project_branch_id,
    )
    session.add(org)
    session.commit()
    session.refresh(org)
    return org


def _draft(
    session: Session,
    project: Project,
    *,
    org: Entity,
    recipients: list[dict[str, str]] | None,
    recipient_email: str | None = None,
    project_branch_id: uuid.UUID | None = None,
) -> Entity:
    properties: dict[str, Any] = {
        "subject": "Partnership with St Mary",
        "body": "Hello from the diocese.",
        "target_parish": str(org.id),
    }
    if recipients is not None:
        properties["recipients"] = recipients
    if recipient_email is not None:
        properties["recipient_email"] = recipient_email
    draft = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="email_draft",
        canonical_name="Outreach to St Mary",
        properties=properties,
        project_branch_id=project_branch_id,
    )
    session.add(draft)
    session.commit()
    session.refresh(draft)
    return draft


def _send_type(session: Session, project: Project, admin_user, *, requires_approval: bool = False):
    policy: dict[str, Any] = (
        {"requires_approval": True, "required_role": "editor"}
        if requires_approval
        else {"requires_approval": False, "allow_auto_execute": True}
    )
    return create_operation_type(
        session,
        project=project,
        name="send_approved_email",
        display_name="Send approved email",
        target_entity_type="email_draft",
        allowed_source_states=["drafted"],
        resulting_state="sent",
        approval_policy=policy,
        execution_adapter="email",
        adapter_config={"from_address": "outreach@diocese.org"},
        effect_schema=_EFFECT_SCHEMA,
        actor_id=admin_user.id,
    )


def _configure_resend_secret(session: Session, project: Project) -> None:
    from backend.modules.tenants.secrets import set_secret

    if session.get(Tenant, project.tenant_id) is None:
        session.add(Tenant(id=project.tenant_id, name="Diocese", slug="diocese-tenant"))
        session.commit()
    set_secret(session, tenant_id=project.tenant_id, key="resend.api_key", value="re_test_key")
    session.commit()


def _org_states(session: Session, org: Entity) -> list[OntologyObjectState]:
    return list(
        session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == org.id)
        ).all()
    )


def _run(session: Session, operation_type, draft: Entity, admin_user):
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=draft,
        parameters={},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    execute_operation_run(
        session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    session.commit()
    session.refresh(run)
    return run


# ---------------------------------------------------------------------------
# One email to all three recipients + parish marked contacted (live send)
# ---------------------------------------------------------------------------


def test_live_send_addresses_all_recipients_and_marks_parish_contacted(
    db_session: Session, project: Project, admin_user, fake_resend: _FakeResend
) -> None:
    _org_type(db_session, project)
    _configure_resend_secret(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)
    operation_type = _send_type(db_session, project, admin_user)

    run = _run(db_session, operation_type, draft, admin_user)

    assert run.status == "succeeded"
    # ONE Resend call carrying all three addresses in To.
    assert len(fake_resend.calls) == 1
    assert fake_resend.calls[0]["json"]["to"] == [
        "priest@example.org",
        "principal@stmary.org",
        "faith@stmary.org",
    ]
    assert run.result["to"] == [
        "priest@example.org",
        "principal@stmary.org",
        "faith@stmary.org",
    ]
    # The parish moved to contacted for real (one live state row).
    states = _org_states(db_session, org)
    assert len(states) == 1
    assert states[0].state == "contacted"
    assert states[0].project_branch_id is None


def test_live_send_stamps_sent_record_on_draft_and_spawns_no_touch(
    db_session: Session, project: Project, admin_user, fake_resend: _FakeResend
) -> None:
    """A sent draft IS the Outreach sent record: it moves to ``sent`` and carries
    its own provider_message_id + sent_at, and no separate email_touch entity is
    created."""
    _org_type(db_session, project)
    _configure_resend_secret(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)
    operation_type = _send_type(db_session, project, admin_user)

    run = _run(db_session, operation_type, draft, admin_user)

    assert run.status == "succeeded"
    db_session.refresh(draft)
    # The delivery record is folded onto the draft (fake Resend returns this id).
    assert draft.properties["provider_message_id"] == "resend-message-1"
    assert isinstance(draft.properties["sent_at"], str) and draft.properties["sent_at"]
    # The send-audit fields are preserved (no audit data lost).
    assert draft.properties["sent_subject"] == "Partnership with St Mary"
    # The draft itself moved to `sent` (via the operation's resulting_state).
    draft_states = list(
        db_session.exec(
            select(OntologyObjectState).where(OntologyObjectState.entity_id == draft.id)
        ).all()
    )
    assert len(draft_states) == 1
    assert draft_states[0].state == "sent"
    # No separate email_touch entity was spawned - the draft carries the record.
    touches = list(db_session.exec(select(Entity).where(Entity.entity_type == "email_touch")).all())
    assert touches == []


def test_single_recipient_email_still_works_when_recipients_absent(
    db_session: Session, project: Project, admin_user, fake_resend: _FakeResend
) -> None:
    _org_type(db_session, project)
    _configure_resend_secret(db_session, project)
    org = _org(db_session, project)
    # No `recipients` list at all; the legacy single recipient_email must send.
    draft = _draft(
        db_session,
        project,
        org=org,
        recipients=None,
        recipient_email="solo@stmary.org",
    )
    operation_type = _send_type(db_session, project, admin_user)

    run = _run(db_session, operation_type, draft, admin_user)

    assert run.status == "succeeded"
    assert fake_resend.calls[0]["json"]["to"] == ["solo@stmary.org"]
    assert _org_states(db_session, org)[0].state == "contacted"


def test_empty_recipients_and_no_single_recipient_fails_loudly(
    db_session: Session, project: Project, admin_user, fake_resend: _FakeResend
) -> None:
    _org_type(db_session, project)
    _configure_resend_secret(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=[])  # empty, no recipient_email
    operation_type = _send_type(db_session, project, admin_user)

    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=draft,
        parameters={},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    with pytest.raises(OperationValidationError, match="email run payload requires a recipient"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )

    assert run.status == "failed"
    assert fake_resend.calls == []


def test_recipient_missing_email_fails_loudly_never_silently_dropped(
    db_session: Session, project: Project, admin_user, fake_resend: _FakeResend
) -> None:
    _org_type(db_session, project)
    _configure_resend_secret(db_session, project)
    org = _org(db_session, project)
    draft = _draft(
        db_session,
        project,
        org=org,
        recipients=[
            {"name": "Fr. Quennell", "email": "priest@example.org", "role": "priest"},
            {"name": "No Email", "email": "", "role": "principal"},
        ],
    )
    operation_type = _send_type(db_session, project, admin_user)

    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=draft,
        parameters={},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    with pytest.raises(OperationValidationError, match="has no email address"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
    assert run.status == "failed"
    assert fake_resend.calls == []


def test_invalid_recipient_address_fails_before_any_send(
    db_session: Session, project: Project, admin_user, fake_resend: _FakeResend
) -> None:
    _org_type(db_session, project)
    _configure_resend_secret(db_session, project)
    org = _org(db_session, project)
    draft = _draft(
        db_session,
        project,
        org=org,
        recipients=[{"name": "Bad", "email": "not-an-address", "role": "priest"}],
    )
    operation_type = _send_type(db_session, project, admin_user)

    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=draft,
        parameters={},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    with pytest.raises(OperationValidationError, match="is not an address"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )
    assert run.status == "failed"
    assert fake_resend.calls == []


# ---------------------------------------------------------------------------
# linked_all:drafted_to marks EVERY recipient person contacted
# ---------------------------------------------------------------------------


def test_live_send_marks_all_recipient_persons_and_parish_contacted(
    db_session: Session, project: Project, admin_user, fake_resend: _FakeResend
) -> None:
    _org_type(db_session, project)
    _person_type(db_session, project)
    _configure_resend_secret(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)
    persons = [
        _person(db_session, project, "Fr. Quennell"),
        _person(db_session, project, "Jane Doe"),
        _person(db_session, project, "Sam Lee"),
    ]
    for person in persons:
        _drafted_to(db_session, project, draft, person)
    operation_type = _send_type(db_session, project, admin_user)

    run = _run(db_session, operation_type, draft, admin_user)

    assert run.status == "succeeded"
    # The parish moved to contacted for real (unchanged behavior).
    assert _org_states(db_session, org)[0].state == "contacted"
    # EVERY recipient person moved to contacted for real (one live row each).
    for person in persons:
        states = _person_states(db_session, person)
        assert len(states) == 1
        assert states[0].state == "contacted"
        assert states[0].project_branch_id is None
    # The fan-out effect entry reports all three recipients.
    fan_out = next(
        effect
        for effect in run.result["graph_effects"]["applied"]
        if effect.get("entity_ref") == "linked_all:drafted_to"
    )
    assert {entry["entity_id"] for entry in fan_out["entities"]} == {
        str(person.id) for person in persons
    }
    assert all(entry["state"] == "contacted" for entry in fan_out["entities"])


def test_send_with_zero_drafted_to_marks_parish_and_recipients_are_a_noop(
    db_session: Session, project: Project, admin_user, fake_resend: _FakeResend
) -> None:
    _org_type(db_session, project)
    _person_type(db_session, project)
    _configure_resend_secret(db_session, project)
    org = _org(db_session, project)
    # A draft with recipients for the adapter but NO drafted_to edges: nobody to
    # mark. The send + parish mark must still succeed; the fan-out is a no-op.
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)
    operation_type = _send_type(db_session, project, admin_user)

    run = _run(db_session, operation_type, draft, admin_user)

    assert run.status == "succeeded"
    assert len(fake_resend.calls) == 1
    assert _org_states(db_session, org)[0].state == "contacted"
    fan_out = next(
        effect
        for effect in run.result["graph_effects"]["applied"]
        if effect.get("entity_ref") == "linked_all:drafted_to"
    )
    assert fan_out["entities"] == []


def test_live_send_dedupes_multiply_linked_recipient_to_one_state_row(
    db_session: Session, project: Project, admin_user, fake_resend: _FakeResend
) -> None:
    _org_type(db_session, project)
    _person_type(db_session, project)
    _configure_resend_secret(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)
    person = _person(db_session, project, "Fr. Quennell")
    # Two drafted_to edges to the SAME person: the fan-out marks them once.
    _drafted_to(db_session, project, draft, person)
    _drafted_to(db_session, project, draft, person)
    operation_type = _send_type(db_session, project, admin_user)

    run = _run(db_session, operation_type, draft, admin_user)

    assert run.status == "succeeded"
    states = _person_states(db_session, person)
    assert len(states) == 1
    assert states[0].state == "contacted"
    fan_out = next(
        effect
        for effect in run.result["graph_effects"]["applied"]
        if effect.get("entity_ref") == "linked_all:drafted_to"
    )
    assert [entry["entity_id"] for entry in fan_out["entities"]] == [str(person.id)]


def test_resolve_entity_refs_linked_all_resolves_all_and_dedupes(
    db_session: Session, project: Project
) -> None:
    _org_type(db_session, project)
    _person_type(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)
    a = _person(db_session, project, "Fr. Quennell")
    b = _person(db_session, project, "Jane Doe")
    _drafted_to(db_session, project, draft, a)
    _drafted_to(db_session, project, draft, b)
    _drafted_to(db_session, project, draft, a)  # duplicate edge to a

    resolved = _resolve_entity_refs(
        db_session,
        _ref_run(project, draft),
        _ref_context(db_session, draft),
        "linked_all:drafted_to",
    )
    assert {entity.id for entity in resolved} == {a.id, b.id}
    assert len(resolved) == 2  # de-duped despite the extra edge


def test_resolve_entity_refs_linked_all_zero_links_is_noop_not_error(
    db_session: Session, project: Project
) -> None:
    _org_type(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)
    # No drafted_to edges at all: an empty list, NOT an error.
    resolved = _resolve_entity_refs(
        db_session,
        _ref_run(project, draft),
        _ref_context(db_session, draft),
        "linked_all:drafted_to",
    )
    assert resolved == []


def test_effect_schema_validation_accepts_linked_all_ref(
    db_session: Session, project: Project
) -> None:
    _org_type(db_session, project)
    validate_effect_schema(
        db_session,
        project=project,
        target_entity_type="email_draft",
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "update_entity_state",
                    "entity_ref": "linked_all:drafted_to",
                    "state": "contacted",
                }
            ],
        },
    )


# ---------------------------------------------------------------------------
# Reviewer-editable surface exposes the recipient list
# ---------------------------------------------------------------------------


def test_editable_surface_exposes_recipients_list(
    db_session: Session, project: Project, admin_user
) -> None:
    _org_type(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)
    operation_type = _send_type(db_session, project, admin_user, requires_approval=True)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=draft,
        parameters={},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    surface = derive_editable_surface(
        operation_type,
        run,
        draft,
        rendered_properties=dict(draft.properties or {}),
        values_withheld=False,
    )
    target = {field.name: field for field in surface.target_properties}
    assert "recipients" in target
    assert target["recipients"].readonly is False
    assert target["recipients"].value == _THREE_RECIPIENTS
    # The legacy single-recipient fields stay editable too (backward compat).
    assert "recipient_email" in target
    assert "subject" in target


# ---------------------------------------------------------------------------
# target_property_entity:<prop> entity ref resolution
# ---------------------------------------------------------------------------


def _ref_context(session: Session, target: Entity) -> _EffectContext:
    return _EffectContext(target=target, session=session)


def _ref_run(project: Project, target: Entity):
    from types import SimpleNamespace

    return SimpleNamespace(
        parameters={},
        project_id=project.id,
        tenant_id=project.tenant_id,
        target_entity_id=target.id,
    )


def test_target_property_entity_ref_resolves_by_id(db_session: Session, project: Project) -> None:
    _org_type(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)

    resolved = _resolve_entity_ref(
        db_session,
        _ref_run(project, draft),
        _ref_context(db_session, draft),
        "target_property_entity:target_parish",
    )
    assert resolved.id == org.id


def test_target_property_entity_ref_resolves_by_canonical_name(
    db_session: Session, project: Project
) -> None:
    _org_type(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)
    draft.properties = {**draft.properties, "target_parish": "St Mary Parish"}
    db_session.add(draft)
    db_session.commit()

    resolved = _resolve_entity_ref(
        db_session,
        _ref_run(project, draft),
        _ref_context(db_session, draft),
        "target_property_entity:target_parish",
    )
    assert resolved.id == org.id


def test_target_property_entity_ref_missing_value_is_loud(
    db_session: Session, project: Project
) -> None:
    _org_type(db_session, project)
    org = _org(db_session, project)
    draft = _draft(db_session, project, org=org, recipients=_THREE_RECIPIENTS)
    draft.properties = {k: v for k, v in draft.properties.items() if k != "target_parish"}
    db_session.add(draft)
    db_session.commit()

    with pytest.raises(OperationValidationError, match="no 'target_parish' value"):
        _resolve_entity_ref(
            db_session,
            _ref_run(project, draft),
            _ref_context(db_session, draft),
            "target_property_entity:target_parish",
        )


def test_target_property_entity_ref_ambiguous_name_is_loud(
    db_session: Session, project: Project
) -> None:
    _org_type(db_session, project)
    org_a = _org(db_session, project)
    _org(db_session, project)  # a second "St Mary Parish"
    draft = _draft(db_session, project, org=org_a, recipients=_THREE_RECIPIENTS)
    draft.properties = {**draft.properties, "target_parish": "St Mary Parish"}
    db_session.add(draft)
    db_session.commit()

    with pytest.raises(OperationValidationError, match="multiple entities named"):
        _resolve_entity_ref(
            db_session,
            _ref_run(project, draft),
            _ref_context(db_session, draft),
            "target_property_entity:target_parish",
        )


def test_effect_schema_validation_accepts_target_property_entity_ref(
    db_session: Session, project: Project
) -> None:
    _org_type(db_session, project)
    validate_effect_schema(
        db_session,
        project=project,
        target_entity_type="email_draft",
        effect_schema=_EFFECT_SCHEMA,
    )


# ---------------------------------------------------------------------------
# The project-scoped operation-definition upgrade script
# ---------------------------------------------------------------------------


def test_definition_script_upgrades_send_op_and_is_idempotent(
    db_session: Session, project: Project, admin_user
) -> None:
    from backend.scripts.integrations.multi_recipient_outreach_operation import (
        DESIRED_EFFECT_SCHEMA,
        DESIRED_PARAMETER_SCHEMA,
    )
    from backend.scripts.integrations.multi_recipient_outreach_operation import (
        apply as apply_definition,
    )

    _org_type(db_session, project)
    # A pre-existing send op with a STALE, single-recipient effect schema.
    op = create_operation_type(
        db_session,
        project=project,
        name="send_approved_email",
        display_name="Send approved email",
        target_entity_type="email_draft",
        allowed_source_states=["drafted"],
        resulting_state="sent",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="email",
        adapter_config={"from_address": "outreach@diocese.org"},
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {"sent_to": {"target_property": "recipient_email"}},
                }
            ],
        },
        actor_id=admin_user.id,
    )
    db_session.commit()

    first = apply_definition(db_session, project, do_write=True)
    db_session.commit()
    assert first["applied"] is True
    assert first["types_declaring_contacted"] == ["organization"]
    db_session.refresh(op)
    assert op.effect_schema == DESIRED_EFFECT_SCHEMA
    assert op.parameter_schema == DESIRED_PARAMETER_SCHEMA
    # Preserved fields are untouched.
    assert op.resulting_state == "sent"
    assert op.adapter_config == {"from_address": "outreach@diocese.org"}

    # A second run is a no-op.
    second = apply_definition(db_session, project, do_write=True)
    assert second["already_current"] is True
    assert second["applied"] is False


def test_definition_script_ships_recipient_mark_and_check_writes_nothing(
    db_session: Session, project: Project, admin_user
) -> None:
    from backend.scripts.integrations.multi_recipient_outreach_operation import (
        CONTACTED_STATE,
        DESIRED_EFFECT_SCHEMA,
    )
    from backend.scripts.integrations.multi_recipient_outreach_operation import (
        apply as apply_definition,
    )

    # The shipped schema marks every drafted_to recipient contacted.
    assert {
        "kind": "update_entity_state",
        "entity_ref": "linked_all:drafted_to",
        "state": CONTACTED_STATE,
    } in DESIRED_EFFECT_SCHEMA["effects"]

    _org_type(db_session, project)
    op = create_operation_type(
        db_session,
        project=project,
        name="send_approved_email",
        display_name="Send approved email",
        target_entity_type="email_draft",
        allowed_source_states=["drafted"],
        resulting_state="sent",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter="email",
        adapter_config={"from_address": "outreach@diocese.org"},
        effect_schema={
            "version": 1,
            "effects": [
                {
                    "kind": "update_target_properties",
                    "properties": {"sent_to": {"target_property": "recipient_email"}},
                }
            ],
        },
        actor_id=admin_user.id,
    )
    db_session.commit()

    # --check (do_write=False): report the plan, write nothing.
    plan = apply_definition(db_session, project, do_write=False)
    assert plan["already_current"] is False
    assert plan["applied"] is False
    db_session.refresh(op)
    assert op.effect_schema != DESIRED_EFFECT_SCHEMA  # dry-run left it stale


def test_definition_script_reports_missing_operation(db_session: Session, project: Project) -> None:
    from backend.scripts.integrations.multi_recipient_outreach_operation import (
        apply as apply_definition,
    )

    _org_type(db_session, project)
    result = apply_definition(db_session, project, do_write=True)
    assert result["status"] == "operation_not_found"
