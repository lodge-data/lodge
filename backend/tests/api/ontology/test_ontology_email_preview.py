"""The approval email preview shows what would send, and sends nothing.

The preview is rendered for every pending email operation the moment an
operator opens the approval queue. If it can reach a provider, merely *looking*
at a queue of outreach delivers it -- irreversibly, to real recipients, with no
approval. These tests pin both halves of that contract: no transport is ever
touched, and the From shown is the mailbox the send would really use.
"""

from __future__ import annotations

import smtplib

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.modules.communications.email_sender as email_sender
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.ontology.operations import create_operation_run, create_operation_type

pytestmark = pytest.mark.integration


class _ExplodingTransport:
    """Any provider call from a preview is the bug these tests exist to catch."""

    HTTPError = Exception

    def post(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("the email preview reached a provider")

    def __call__(self, *args: object, **kwargs: object) -> None:
        raise AssertionError("the email preview opened an SMTP connection")


@pytest.fixture
def no_transport(monkeypatch: pytest.MonkeyPatch) -> None:
    exploding = _ExplodingTransport()
    monkeypatch.setattr(email_sender, "httpx", exploding)
    monkeypatch.setattr(smtplib, "SMTP", exploding)


def _draft_type(session: Session, project: Project) -> None:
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
                    {"name": "sent", "display_name": "Sent"},
                ],
            },
        )
    )
    session.commit()


def _draft(session: Session, project: Project) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="email_draft",
        canonical_name="Supplier outreach",
        properties={
            "subject": "Quarterly supplier onboarding check-in",
            "body": "Dear Alex,",
            "recipient_addresses": ["ops@northstar.example", "alex@northstar.example"],
        },
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _pending_send_run(
    session: Session,
    project: Project,
    admin_user,
    *,
    provider: str | None,
    execution_adapter: str = "email",
):
    _draft_type(session, project)
    adapter_config: dict[str, object] = {}
    if provider is not None:
        adapter_config["provider"] = provider
    operation_type = create_operation_type(
        session,
        project=project,
        name="send_approved_campaign_email",
        display_name="Send approved campaign email",
        target_entity_type="email_draft",
        allowed_source_states=["drafted"],
        resulting_state="sent",
        approval_policy={"requires_approval": True, "required_role": "editor"},
        execution_adapter=execution_adapter,
        adapter_config=adapter_config,
        actor_id=admin_user.id,
    )
    run = create_operation_run(
        session,
        operation_type=operation_type,
        target_entity=_draft(session, project),
        parameters={},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    session.commit()
    return run


def _ensure_tenant(session: Session, project: Project) -> None:
    if session.get(Tenant, project.tenant_id) is None:
        session.add(Tenant(id=project.tenant_id, name="Preview Tenant", slug="preview-tenant"))
        session.commit()


def _configure_tenant_smtp(session: Session, project: Project) -> None:
    """Tenant SMTP credentials good enough that a send would really go out."""
    from backend.modules.tenants.secrets import set_secret

    _ensure_tenant(session, project)
    set_secret(session, tenant_id=project.tenant_id, key="smtp.username", value="ops@example.com")
    set_secret(session, tenant_id=project.tenant_id, key="smtp.password", value="abcd" * 4)
    session.commit()


def _configure_personal_gmail(
    session: Session,
    project: Project,
    user,
    address: str,
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
):
    """What Profile -> Email sending writes: the user's own Gmail login."""
    from backend.modules.communications.user_email_identity import set_user_email_account
    from backend.tests.support.gmail_login import fake_google, gmail_login

    _ensure_tenant(session, project)
    google = fake_google(monkeypatch, address, session_factory)
    login = gmail_login(session, user, tenant_id=project.tenant_id)
    set_user_email_account(
        session,
        user_id=user.id,
        tenant_id=project.tenant_id,
        provider="gmail",
        from_address=None,
        reply_to=None,
        gmail_account_id=login.id,
    )
    session.commit()
    return google


def test_email_preview_resolves_payload_without_sending(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    no_transport: None,
) -> None:
    """Fully deliverable credentials, and the preview still sends nothing."""
    _configure_tenant_smtp(db_session, project)
    run = _pending_send_run(db_session, project, admin_user, provider="smtp")

    response = admin_client.get(f"/api/ontology/operation-runs/{run.id}/email-preview")

    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["recipient_error"] is None
    assert preview["to"] == ["ops@northstar.example", "alex@northstar.example"]
    assert preview["subject"] == "Quarterly supplier onboarding check-in"
    assert preview["body"] == "Dear Alex,"
    # Nothing was delivered, so the draft carries no delivery stamp and the run
    # is still waiting for its approval.
    target = db_session.get(Entity, run.target_entity_id)
    assert target is not None
    assert "sent_at" not in (target.properties or {})
    assert "provider_message_id" not in (target.properties or {})
    db_session.refresh(run)
    assert run.status == "pending_approval"


def test_email_preview_is_empty_for_an_operation_that_sends_no_email(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    no_transport: None,
) -> None:
    """The review queue asks for a preview on every pending run; a run with no
    email has nothing to preview, which is not a conflict (it used to 409)."""
    run = _pending_send_run(
        db_session, project, admin_user, provider=None, execution_adapter="noop"
    )

    response = admin_client.get(f"/api/ontology/operation-runs/{run.id}/email-preview")

    assert response.status_code == 204, response.text
    assert response.content == b""


def test_email_preview_shows_the_personal_mailbox_a_send_would_use(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    no_transport: None,
    monkeypatch: pytest.MonkeyPatch,
    session_factory,
) -> None:
    """A mailbox configured under Profile -> Email sending is what an approval
    would send from, so it is what the preview shows -- even with no tenant
    SMTP secret anywhere, and even before the run has an approver."""
    google = _configure_personal_gmail(
        db_session, project, admin_user, "alex@example.com", monkeypatch, session_factory
    )
    run = _pending_send_run(db_session, project, admin_user, provider="smtp")

    response = admin_client.get(f"/api/ontology/operation-runs/{run.id}/email-preview")

    assert response.status_code == 200, response.text
    assert google.sends == []
    preview = response.json()
    assert preview["from_address"] == "alex@example.com"
    assert preview["recipient_error"] is None


def test_email_preview_reports_a_missing_sender_without_a_recipient_error(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    no_transport: None,
) -> None:
    """An unconfigured sender is a From problem, never a To problem. The
    recipient list stands on its own so a credential gap cannot masquerade as a
    missing recipient in the approval card."""
    run = _pending_send_run(db_session, project, admin_user, provider="smtp")

    response = admin_client.get(f"/api/ontology/operation-runs/{run.id}/email-preview")

    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["from_address"] is None
    assert preview["recipient_error"] is None
    assert preview["to"] == ["ops@northstar.example", "alex@northstar.example"]


def test_email_preview_reports_a_real_recipient_error(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
    admin_user,
    no_transport: None,
) -> None:
    """A payload with no addressable recipient still surfaces as one."""
    run = _pending_send_run(db_session, project, admin_user, provider="smtp")
    target = db_session.get(Entity, run.target_entity_id)
    assert target is not None
    target.properties = {**(target.properties or {}), "recipient_addresses": []}
    db_session.add(target)
    db_session.commit()

    response = admin_client.get(f"/api/ontology/operation-runs/{run.id}/email-preview")

    assert response.status_code == 200, response.text
    preview = response.json()
    assert preview["to"] == []
    assert "requires a recipient" in (preview["recipient_error"] or "")
