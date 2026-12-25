"""Gmail as an outbound email provider next to Resend.

Covers the three layers of the provider switch:
- ``gmail_sender``: connector resolution rules and the Gmail API send
  (MIME assembly, auth header, error mapping).
- the ontology operation ``email`` adapter's ``adapter_config.provider``.
- the managed-pipeline email writeback's ``spec.provider``.
"""

from __future__ import annotations

import base64
import uuid
from datetime import datetime, timezone
from email import message_from_bytes
from typing import Any

import pytest
from sqlmodel import Session

import backend.core.connectors.oauth.flow as oauth_flow
import backend.modules.communications.gmail_sender as gmail_sender
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.connectors.security.crypto import encrypt_credentials
from backend.models.connectors.configs import ConnectorConfig
from backend.models.pipelines import ManagedPipelineWritebackEffect
from backend.models.projects.projects import Project
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.managed_pipelines.graph.execution import ExecutionNode
from backend.modules.managed_pipelines.runtime.writeback_delivery import (
    email_spec,
    send_email,
)
from backend.tests.support.gmail_login import FakeResponse


def _gmail_connector(
    session: Session,
    project: Project,
    *,
    display_name: str = "Athletics Gmail",
    status: str = "active",
    credentials: dict[str, Any] | None = None,
) -> ConnectorConfig:
    connector = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="gmail",
        display_name=display_name,
        credentials_encrypted=encrypt_credentials(
            credentials if credentials is not None else {"refresh_token": "refresh-1"}
        ),
        status=status,
    )
    session.add(connector)
    session.commit()
    session.refresh(connector)
    return connector


@pytest.fixture
def gmail_transport(monkeypatch: pytest.MonkeyPatch):
    """Capture the Gmail API POST and stub the OAuth refresh."""
    calls: dict[str, Any] = {"posts": [], "refreshes": []}

    def _fake_refresh(spec, refresh_token, **_kwargs):
        calls["refreshes"].append(refresh_token)
        return {"access_token": "fresh-access-token"}

    def _fake_post(url, *, headers, json, timeout):
        calls["posts"].append({"url": url, "headers": headers, "json": json})
        return FakeResponse(200, {"id": "gmail-message-7"})

    monkeypatch.setattr(oauth_flow, "refresh_access_token", _fake_refresh)
    monkeypatch.setattr(gmail_sender.httpx, "post", _fake_post)
    return calls


# --- connector resolution ---------------------------------------------------


def test_resolve_requires_an_active_gmail_connector(db_session: Session, project: Project) -> None:
    with pytest.raises(EmailDeliveryError, match="no active Gmail connector"):
        gmail_sender.resolve_gmail_connector(
            db_session, tenant_id=project.tenant_id, project_id=project.id
        )


def test_resolve_single_active_connector_wins(db_session: Session, project: Project) -> None:
    _gmail_connector(db_session, project, display_name="Old", status="disconnected")
    active = _gmail_connector(db_session, project)

    resolved = gmail_sender.resolve_gmail_connector(
        db_session, tenant_id=project.tenant_id, project_id=project.id
    )
    assert resolved.id == active.id


def test_resolve_multiple_connectors_demands_connector_id(
    db_session: Session, project: Project
) -> None:
    first = _gmail_connector(db_session, project, display_name="A")
    _gmail_connector(db_session, project, display_name="B")

    with pytest.raises(EmailDeliveryError, match="set connector_id"):
        gmail_sender.resolve_gmail_connector(
            db_session, tenant_id=project.tenant_id, project_id=project.id
        )
    resolved = gmail_sender.resolve_gmail_connector(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_id=first.id,
    )
    assert resolved.id == first.id


def test_resolve_rejects_foreign_or_wrong_type_connector(
    db_session: Session, project: Project
) -> None:
    other = ConnectorConfig(
        tenant_id=project.tenant_id,
        project_id=project.id,
        connector_type="rss_atom",
        display_name="Feed",
        credentials_encrypted=encrypt_credentials({}),
        status="active",
    )
    db_session.add(other)
    db_session.commit()

    with pytest.raises(EmailDeliveryError, match="does not reference a Gmail connector"):
        gmail_sender.resolve_gmail_connector(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            connector_id=other.id,
        )
    with pytest.raises(EmailDeliveryError, match="does not reference a Gmail connector"):
        gmail_sender.resolve_gmail_connector(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            connector_id=uuid.uuid4(),
        )


# --- the send itself --------------------------------------------------------


def test_send_gmail_email_builds_mime_and_authenticates(
    db_session: Session, project: Project, gmail_transport
) -> None:
    _gmail_connector(db_session, project)

    result = gmail_sender.send_gmail_email(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        to=["a@example.com", "b@example.com"],
        subject="Game week plan",
        text="Zone pricing update inside.",
        html="<p>Zone pricing update inside.</p>",
        reply_to="ops@example.com",
    )

    assert result == {
        "provider": "gmail",
        "status_code": 200,
        "provider_message_id": "gmail-message-7",
        "provider_thread_id": None,
    }
    assert gmail_transport["refreshes"] == ["refresh-1"]
    post = gmail_transport["posts"][0]
    assert post["url"].endswith("/users/me/messages/send")
    assert post["headers"]["Authorization"] == "Bearer fresh-access-token"
    message = message_from_bytes(base64.urlsafe_b64decode(post["json"]["raw"]))
    assert message["To"] == "a@example.com, b@example.com"
    assert message["Subject"] == "Game week plan"
    assert message["Reply-To"] == "ops@example.com"
    parts = {part.get_content_type() for part in message.walk()}
    assert "text/plain" in parts and "text/html" in parts


def test_send_gmail_email_maps_insufficient_scope_to_allow_sending_hint(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    _gmail_connector(db_session, project)
    monkeypatch.setattr(
        oauth_flow, "refresh_access_token", lambda spec, token, **_kwargs: {"access_token": "t"}
    )
    monkeypatch.setattr(
        gmail_sender.httpx,
        "post",
        lambda url, *, headers, json, timeout: FakeResponse(
            403, {"error": {"message": "Request had insufficient authentication scopes."}}
        ),
    )

    with pytest.raises(EmailDeliveryError, match="allow sending on the Gmail connection"):
        gmail_sender.send_gmail_email(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            to="a@example.com",
            subject="s",
            text="body",
        )


def test_send_gmail_email_requires_usable_credentials(
    db_session: Session, project: Project
) -> None:
    _gmail_connector(db_session, project, credentials={})

    with pytest.raises(EmailDeliveryError, match="reconnect the account"):
        gmail_sender.send_gmail_email(
            db_session,
            tenant_id=project.tenant_id,
            project_id=project.id,
            to="a@example.com",
            subject="s",
            text="body",
        )


# --- ontology operation adapter provider switch -----------------------------


def _gmail_email_operation(db_session: Session, project: Project, admin_user):
    from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
    from backend.modules.ontology.operations import create_operation_type

    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="outreach_draft",
            display_name="Outreach Draft",
            stratum="operational",
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "sent", "display_name": "Sent"},
                ],
            },
        )
    )
    db_session.commit()
    return create_operation_type(
        db_session,
        project=project,
        name="send_via_gmail",
        display_name="Send via Gmail",
        target_entity_type="outreach_draft",
        allowed_source_states=["new"],
        resulting_state="sent",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="email",
        adapter_config={"provider": "gmail"},
        actor_id=admin_user.id,
    )


def test_email_adapter_provider_gmail_sends_through_connector(
    db_session: Session, project: Project, admin_user, gmail_transport
) -> None:
    from backend.models.knowledge.entities import Entity
    from backend.modules.ontology.operations import (
        create_operation_run,
        execute_operation_run,
    )

    _gmail_connector(db_session, project)
    operation_type = _gmail_email_operation(db_session, project, admin_user)
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="outreach_draft",
        canonical_name="Draft to Coach",
        properties={
            "recipient_email": "coach@example.com",
            "subject": "Season kickoff",
            "body": "See you at Camp Randall.",
        },
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)

    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        source_refs=[],
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()
    executed = execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()

    assert executed.result["provider"] == "gmail"
    assert executed.result["delivered"] is True
    assert executed.result["provider_message_id"] == "gmail-message-7"
    post = gmail_transport["posts"][0]
    message = message_from_bytes(base64.urlsafe_b64decode(post["json"]["raw"]))
    assert message["To"] == "coach@example.com"
    assert message["Subject"] == "Season kickoff"


def test_email_adapter_rejects_unknown_provider(
    db_session: Session, project: Project, admin_user
) -> None:
    from backend.models.knowledge.entities import Entity
    from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
    from backend.modules.ontology.operations import (
        OperationValidationError,
        create_operation_run,
        create_operation_type,
        execute_operation_run,
    )

    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="note",
            display_name="Note",
            stratum="operational",
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [{"name": "new", "display_name": "New"}],
            },
        )
    )
    db_session.commit()
    operation_type = create_operation_type(
        db_session,
        project=project,
        name="send_badly",
        display_name="Send badly",
        target_entity_type="note",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="email",
        adapter_config={"provider": "sendgrid"},
        actor_id=admin_user.id,
    )
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="note",
        canonical_name="n",
        properties={"recipient_email": "a@example.com", "subject": "s", "body": "b"},
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        source_refs=[],
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
    )
    db_session.commit()

    with pytest.raises(OperationValidationError, match="provider must be"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["admin"],
        )


# --- managed-pipeline email writeback ---------------------------------------


def _email_node(config: dict | None = None) -> ExecutionNode:
    return ExecutionNode(
        node_key="mail_out",
        node_type="notification",
        config={
            "destination": "email",
            "delivery_destination": "recipient@example.com",
            "subject": "Deliverable ready",
            "message_template": "Report attached.",
            **(config or {}),
        },
        dependencies=[],
        enabled=True,
    )


def test_email_spec_carries_provider_and_connector(project: Project) -> None:
    connector_id = str(uuid.uuid4())
    spec = email_spec(_email_node({"provider": "gmail", "connector_id": connector_id}))
    assert spec["provider"] == "gmail"
    assert spec["connector_id"] == connector_id
    # Default spec stays provider-free so existing queued payloads and the
    # exact-dict pins in test_managed_pipeline_writebacks keep meaning
    # "resend".
    assert "provider" not in email_spec(_email_node())


def test_send_email_writeback_dispatches_to_gmail(
    db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    connector_id = uuid.uuid4()
    effect = ManagedPipelineWritebackEffect(
        tenant_id=uuid.uuid4(),
        run_id=uuid.uuid4(),
        run_node_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        effect_key="node:email",
        status="sending",
        target_kind="email",
        target_id=None,
        artifact_kind=None,
        artifact_id=None,
        payload={
            "email": email_spec(
                _email_node({"provider": "gmail", "connector_id": str(connector_id)})
            )
        },
    )
    calls: list[dict[str, Any]] = []

    def _fake_gmail_send(session, **kwargs):
        calls.append(kwargs)
        return {"status_code": 200, "provider_message_id": "gmail-message-3"}

    monkeypatch.setattr(
        "backend.modules.communications.gmail_sender.send_gmail_email",
        _fake_gmail_send,
    )

    send_email(db_session, effect=effect, now=datetime.now(timezone.utc))

    assert effect.status == "sent"
    assert effect.payload["email"]["provider_message_id"] == "gmail-message-3"
    assert calls[0]["project_id"] == effect.project_id
    assert calls[0]["connector_id"] == connector_id
    assert calls[0]["to"] == "recipient@example.com"
