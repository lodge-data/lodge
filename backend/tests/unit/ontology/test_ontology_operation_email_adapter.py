from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlmodel import Session, select

import backend.modules.communications.email_sender as email_sender
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_operations import OntologyOperationEvent
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.ontology.operations import (
    OperationValidationError,
    create_operation_run,
    create_operation_type,
    execute_operation_run,
)


def _entity_type(session: Session, project: Project, name: str = "organization") -> None:
    session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name=name,
            display_name=name.title(),
            stratum="operational",
            operational_config={
                "enabled": True,
                "initial_state": "new",
                "states": [
                    {"name": "new", "display_name": "New"},
                    {"name": "contacted", "display_name": "Contacted"},
                ],
            },
        )
    )
    session.commit()


def _entity(
    session: Session,
    project: Project,
    name: str = "Acme Corp",
    properties: dict[str, Any] | None = None,
) -> Entity:
    entity = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name=name,
        properties=properties or {},
    )
    session.add(entity)
    session.commit()
    session.refresh(entity)
    return entity


def _email_operation_type(session: Session, project: Project, admin_user):
    return create_operation_type(
        session,
        project=project,
        name="send_message",
        display_name="Send message",
        target_entity_type="organization",
        allowed_source_states=["new"],
        resulting_state="contacted",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="email",
        adapter_config={"from_address": "sender@example.com", "reply_to": "replies@example.com"},
        actor_id=admin_user.id,
    )


def _email_operation_type_no_sender(session: Session, project: Project, admin_user):
    """An email operation type whose adapter_config omits the sender identity.

    The sender then resolves from the tenant's Resend integration config
    (``resend.from_address`` / ``resend.reply_to`` tenant secrets)."""
    return create_operation_type(
        session,
        project=project,
        name="send_message_tenant_sender",
        display_name="Send message (tenant sender)",
        target_entity_type="organization",
        allowed_source_states=["new"],
        resulting_state="contacted",
        approval_policy={"requires_approval": False, "allow_auto_execute": True},
        execution_adapter="email",
        adapter_config={},
        actor_id=admin_user.id,
    )


def _configure_resend_secret(session: Session, project: Project, key: str = "re_test_key") -> None:
    from backend.modules.tenants.secrets import set_secret

    if session.get(Tenant, project.tenant_id) is None:
        session.add(
            Tenant(id=project.tenant_id, name="Email Test Tenant", slug="email-test-tenant")
        )
        session.commit()
    set_secret(session, tenant_id=project.tenant_id, key="resend.api_key", value=key)
    session.commit()


def _configure_resend_sender(
    session: Session,
    project: Project,
    *,
    from_address: str = "tenant-sender@example.com",
    reply_to: str | None = "tenant-replies@example.com",
) -> None:
    """Store the tenant's Resend sender identity as tenant secrets, mirroring
    what the admin Integrations "Email delivery (Resend)" section writes."""
    from backend.modules.tenants.secrets import set_secret

    set_secret(session, tenant_id=project.tenant_id, key="resend.from_address", value=from_address)
    if reply_to is not None:
        set_secret(session, tenant_id=project.tenant_id, key="resend.reply_to", value=reply_to)
    session.commit()


class _FakeResend:
    """Stand-in for the httpx module inside the email sender."""

    HTTPError = httpx.HTTPError

    def __init__(self, status_code: int = 200, body: dict[str, Any] | None = None) -> None:
        self.status_code = status_code
        self.body = body if body is not None else {"id": "resend-message-1"}
        self.calls: list[dict[str, Any]] = []

    def post(self, url: str, *, json: Any, headers: dict[str, str], timeout: float):
        self.calls.append({"url": url, "json": json, "headers": headers, "timeout": timeout})
        return httpx.Response(self.status_code, json=self.body)


@pytest.fixture
def fake_resend(monkeypatch: pytest.MonkeyPatch) -> _FakeResend:
    fake = _FakeResend()
    monkeypatch.setattr(email_sender, "httpx", fake)
    return fake


def test_email_adapter_sends_and_records_provider_id(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "contact@example.com",
            "subject": "Introduction",
            "body_text": "Hello from the pipeline.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "succeeded"
    assert run.result["adapter"] == "email"
    assert run.result["delivered"] is True
    assert run.result["provider"] == "resend"
    assert run.result["provider_message_id"] == "resend-message-1"
    assert run.result["to"] == ["contact@example.com"]
    call = fake_resend.calls[0]
    assert call["url"] == "https://api.resend.com/emails"
    assert call["headers"]["Authorization"] == "Bearer re_test_key"
    assert call["json"] == {
        "from": "sender@example.com",
        "to": ["contact@example.com"],
        "subject": "Introduction",
        "text": "Hello from the pipeline.",
        "reply_to": "replies@example.com",
    }
    succeeded = db_session.exec(
        select(OntologyOperationEvent).where(
            OntologyOperationEvent.operation_run_id == run.id,
            OntologyOperationEvent.kind == "succeeded",
        )
    ).one()
    assert succeeded.payload["provider_message_id"] == "resend-message-1"


def test_email_adapter_self_sources_from_target_when_parameters_empty(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    entity = _entity(
        db_session,
        project,
        properties={
            "recipient_email": "draft-contact@example.com",
            "subject": "Drafted subject",
            "body": "Body sourced from the draft.",
        },
    )
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "succeeded"
    assert run.result["to"] == ["draft-contact@example.com"]
    call = fake_resend.calls[0]
    assert call["json"] == {
        "from": "sender@example.com",
        "to": ["draft-contact@example.com"],
        "subject": "Drafted subject",
        "text": "Body sourced from the draft.",
        "reply_to": "replies@example.com",
    }


def test_email_adapter_explicit_parameters_override_target_properties(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    entity = _entity(
        db_session,
        project,
        properties={
            "recipient_email": "draft-contact@example.com",
            "subject": "Drafted subject",
            "body": "Body sourced from the draft.",
        },
    )
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "override@example.com",
            "subject": "Override subject",
            "body_text": "Override body.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "succeeded"
    call = fake_resend.calls[0]
    assert call["json"] == {
        "from": "sender@example.com",
        "to": ["override@example.com"],
        "subject": "Override subject",
        "text": "Override body.",
        "reply_to": "replies@example.com",
    }


def test_email_adapter_sources_to_from_param_recipient_addresses(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    """The campaign/outreach flow resolves approved contacts into a plain
    ``recipient_addresses`` list on the run params (the value the approval UI
    edits). It carries no ``to``/``recipients``/``recipient_email``, so it must
    still address a real send from ``recipient_addresses``."""
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    entity = _entity(
        db_session,
        project,
        properties={"subject": "Drafted subject", "body": "Drafted body."},
    )
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "recipient_addresses": ["pastor@example.org", "", "assoc@example.org"],
            "subject": "Campaign subject",
            "body": "Campaign body.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "succeeded"
    # Blank entries are dropped; the surviving addresses form the To list.
    assert run.result["to"] == ["pastor@example.org", "assoc@example.org"]
    assert fake_resend.calls[0]["json"]["to"] == [
        "pastor@example.org",
        "assoc@example.org",
    ]


def test_email_adapter_sources_to_from_draft_recipient_addresses(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    """With empty run params, ``recipient_addresses`` on the target draft is a
    valid self-sourcing To list (same shape the campaign draft stores)."""
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    entity = _entity(
        db_session,
        project,
        properties={
            "recipient_addresses": ["draft-a@example.org", "draft-b@example.org"],
            "subject": "Drafted subject",
            "body": "Drafted body.",
        },
    )
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={},
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "succeeded"
    assert run.result["to"] == ["draft-a@example.org", "draft-b@example.org"]


def test_email_adapter_raises_when_neither_parameters_nor_target_supply_to(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    # The draft supplies subject/body but no recipient_email, and the run
    # carries no parameters, so 'to' resolves to nothing and must fail.
    entity = _entity(
        db_session,
        project,
        properties={"subject": "Drafted subject", "body": "Drafted body."},
    )
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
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


@pytest.mark.parametrize(
    ("parameters", "error_fragment"),
    [
        ({"subject": "Hi", "body_text": "Body"}, "'to'"),
        ({"to": "contact@example.com", "body_text": "Body"}, "'subject'"),
        ({"to": "contact@example.com", "subject": "Hi"}, "'body_text' or 'body_html'"),
    ],
)
def test_email_adapter_missing_fields_fail_the_run(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
    parameters: dict[str, Any],
    error_fragment: str,
) -> None:
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters=parameters,
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    with pytest.raises(OperationValidationError, match="email run payload requires"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )

    assert run.status == "failed"
    assert error_fragment in (run.error or "")
    assert fake_resend.calls == []
    failed = db_session.exec(
        select(OntologyOperationEvent).where(
            OntologyOperationEvent.operation_run_id == run.id,
            OntologyOperationEvent.kind == "failed",
        )
    ).one()
    assert error_fragment in failed.payload["error"]


def test_email_adapter_non_2xx_response_fails_the_run(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fake = _FakeResend(status_code=422, body={"message": "invalid sender"})
    monkeypatch.setattr(email_sender, "httpx", fake)
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "contact@example.com",
            "subject": "Introduction",
            "body_text": "Hello.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    with pytest.raises(OperationValidationError, match="status 422"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )

    assert run.status == "failed"
    assert "status 422" in (run.error or "")
    assert "invalid sender" in (run.error or "")


def test_email_adapter_requires_tenant_secret(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    _entity_type(db_session, project)
    if db_session.get(Tenant, project.tenant_id) is None:
        db_session.add(
            Tenant(id=project.tenant_id, name="Email Test Tenant", slug="email-test-tenant")
        )
        db_session.commit()
    entity = _entity(db_session, project)
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "contact@example.com",
            "subject": "Introduction",
            "body_text": "Hello.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    with pytest.raises(OperationValidationError, match="resend.api_key"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )

    assert run.status == "failed"
    assert fake_resend.calls == []


def test_operation_type_email_adapter_from_address_optional_but_validated(
    db_session: Session,
    project: Project,
    admin_user,
) -> None:
    _entity_type(db_session, project)

    operation_type = _email_operation_type(db_session, project, admin_user)
    assert operation_type.execution_adapter == "email"

    # Empty adapter_config is now accepted — the sender identity falls back to
    # the tenant's Resend integration config (resend.from_address secret).
    tenant_sender = _email_operation_type_no_sender(db_session, project, admin_user)
    assert tenant_sender.execution_adapter == "email"
    assert tenant_sender.adapter_config == {}

    # A from_address supplied inline must still be a valid address.
    with pytest.raises(OperationValidationError, match="from_address"):
        create_operation_type(
            db_session,
            project=project,
            name="send_message_bad",
            display_name="Send message bad",
            target_entity_type="organization",
            execution_adapter="email",
            adapter_config={"from_address": "not-an-address"},
            actor_id=admin_user.id,
        )


def test_email_adapter_uses_tenant_from_address_when_adapter_config_lacks_it(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    _configure_resend_sender(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _email_operation_type_no_sender(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "contact@example.com",
            "subject": "Introduction",
            "body_text": "Hello from the pipeline.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "succeeded"
    call = fake_resend.calls[0]
    # Sender + reply-to were sourced from the tenant's Resend integration
    # config, not from adapter_config (which was empty).
    assert call["json"]["from"] == "tenant-sender@example.com"
    assert call["json"]["reply_to"] == "tenant-replies@example.com"


def test_email_adapter_adapter_config_from_address_overrides_tenant_secret(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    # Tenant config supplies one sender; adapter_config supplies another. The
    # explicit adapter_config value must win.
    _configure_resend_sender(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "contact@example.com",
            "subject": "Introduction",
            "body_text": "Hello.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "succeeded"
    call = fake_resend.calls[0]
    # adapter_config sender/reply-to (sender@ / replies@) beat the tenant
    # secrets (tenant-sender@ / tenant-replies@).
    assert call["json"]["from"] == "sender@example.com"
    assert call["json"]["reply_to"] == "replies@example.com"


def test_email_adapter_raises_when_no_from_address_anywhere(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    _entity_type(db_session, project)
    # API key is configured, but no sender is set in adapter_config OR in the
    # tenant's Resend integration config, so the send must fail — never send
    # from nothing.
    _configure_resend_secret(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _email_operation_type_no_sender(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "contact@example.com",
            "subject": "Introduction",
            "body_text": "Hello.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    with pytest.raises(OperationValidationError, match="configured from_address"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )

    assert run.status == "failed"
    assert fake_resend.calls == []


def test_email_adapter_transport_failure_is_categorical(
    db_session: Session,
    project: Project,
    admin_user,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def _raise_transport(url: str, *, json: Any, headers: dict[str, str], timeout: float):
        raise httpx.ConnectError("secret-bearing message must not leak")

    monkeypatch.setattr(
        email_sender,
        "httpx",
        SimpleNamespace(post=_raise_transport, HTTPError=httpx.HTTPError),
    )
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    entity = _entity(db_session, project)
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "contact@example.com",
            "subject": "Introduction",
            "body_text": "Hello.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    with pytest.raises(OperationValidationError, match="ConnectError"):
        execute_operation_run(
            db_session,
            run=run,
            actor_id=admin_user.id,
            caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        )

    assert run.status == "failed"
    assert "secret-bearing" not in (run.error or "")
    assert "ConnectError" in (run.error or "")


def _configure_user_identity(
    session: Session,
    project: Project,
    user_id,
    *,
    from_address: str | None,
    reply_to: str | None,
) -> None:
    """Set the acting user's per-user sender identity (from/reply-to)."""
    from backend.modules.communications.user_email_identity import (
        set_user_email_identity,
    )

    set_user_email_identity(
        session,
        user_id=user_id,
        tenant_id=project.tenant_id,
        from_address=from_address,
        reply_to=reply_to,
    )
    session.commit()


def test_email_adapter_uses_acting_user_identity_over_tenant_default(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    """The acting user's own sender identity wins over the tenant default when
    adapter_config supplies no sender, so outreach is attributed to the person
    who ran it."""
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    _configure_resend_sender(db_session, project)  # tenant default fallback
    _configure_user_identity(
        db_session,
        project,
        admin_user.id,
        from_address="ansel@parish.example",
        reply_to="ansel-replies@parish.example",
    )
    entity = _entity(db_session, project)
    operation_type = _email_operation_type_no_sender(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "contact@example.com",
            "subject": "Introduction",
            "body_text": "Hello from Ansel.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "succeeded"
    call = fake_resend.calls[0]
    # The executing user's identity beat the tenant default (tenant-sender@).
    assert call["json"]["from"] == "ansel@parish.example"
    assert call["json"]["reply_to"] == "ansel-replies@parish.example"


def test_email_adapter_explicit_config_overrides_user_identity(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    """An explicit adapter_config sender still wins over the acting user's
    identity (the per-operation override is the most specific layer)."""
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    _configure_user_identity(
        db_session,
        project,
        admin_user.id,
        from_address="ansel@parish.example",
        reply_to="ansel-replies@parish.example",
    )
    entity = _entity(db_session, project)
    # adapter_config carries sender@ / replies@ (see _email_operation_type).
    operation_type = _email_operation_type(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "contact@example.com",
            "subject": "Introduction",
            "body_text": "Hello.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "succeeded"
    call = fake_resend.calls[0]
    assert call["json"]["from"] == "sender@example.com"
    assert call["json"]["reply_to"] == "replies@example.com"


def test_email_adapter_user_from_layers_over_tenant_reply_to(
    db_session: Session,
    project: Project,
    admin_user,
    fake_resend: _FakeResend,
) -> None:
    """Each field resolves independently: a user who set only a from address
    sends from it while reply-to still falls back to the tenant default."""
    _entity_type(db_session, project)
    _configure_resend_secret(db_session, project)
    _configure_resend_sender(db_session, project)  # tenant from + reply-to
    _configure_user_identity(
        db_session,
        project,
        admin_user.id,
        from_address="ansel@parish.example",
        reply_to=None,
    )
    entity = _entity(db_session, project)
    operation_type = _email_operation_type_no_sender(db_session, project, admin_user)
    run = create_operation_run(
        db_session,
        operation_type=operation_type,
        target_entity=entity,
        parameters={
            "to": "contact@example.com",
            "subject": "Introduction",
            "body_text": "Hello.",
        },
        actor_id=admin_user.id,
        proposed_by_kind="agent",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )

    execute_operation_run(
        db_session,
        run=run,
        actor_id=admin_user.id,
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
    )
    db_session.commit()

    db_session.refresh(run)
    assert run.status == "succeeded"
    call = fake_resend.calls[0]
    assert call["json"]["from"] == "ansel@parish.example"
    # reply-to had no per-user value, so the tenant default fills it.
    assert call["json"]["reply_to"] == "tenant-replies@example.com"
