"""The sweeps that email a finished export's administrator and expire archives."""

from __future__ import annotations

import uuid
from datetime import timedelta

import pytest
from sqlmodel import Session

import backend.modules.object_storage as object_storage_package
from backend.core.middleware.tenant_context import tenant_scope
from backend.models.access.users import User
from backend.models.base import utcnow
from backend.models.tenants.data_exports import (
    NOTIFICATION_PENDING,
    NOTIFICATION_SENT,
    NOTIFICATION_UNAVAILABLE,
    TenantDataExport,
)
from backend.modules.communications.email_sender import EmailDeliveryError
from backend.modules.communications.onboarding_email import ResendSender
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.tenants import data_export_email
from backend.modules.tenants.data_export_email import deliver_export_ready_emails
from backend.modules.tenants.data_export_expiry import expire_data_exports
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


def _organization(session: Session, *, locale: str | None = None) -> tuple[uuid.UUID, User]:
    suffix = uuid.uuid4().hex[:8]
    tenant = create_tenant(session, name=f"Acme {suffix}", slug=f"acme-{suffix}")
    admin = User(
        id=uuid.uuid4(),
        email=f"admin-{suffix}@example.test",
        display_name="Ada\r\nInjected: header",
        is_admin=True,
        is_active=True,
        tenant_id=tenant.id,
        locale_preference=locale,
    )
    session.add(admin)
    session.commit()
    return tenant.id, admin


def _run(session: Session, tenant_id: uuid.UUID, admin: User, **values) -> TenantDataExport:
    now = utcnow()
    run = TenantDataExport(
        tenant_id=tenant_id,
        requested_by=admin.id,
        status=values.pop("status", "completed"),
        archive_key=values.pop("archive_key", None),
        completed_at=values.pop("completed_at", now),
        expires_at=values.pop("expires_at", now + timedelta(days=7)),
        deadline_at=now + timedelta(days=1),
        **values,
    )
    session.add(run)
    session.commit()
    session.refresh(run)
    return run


@pytest.fixture
def mail(monkeypatch) -> list[dict]:
    sent: list[dict] = []

    def send(**message):
        sent.append(message)
        return {"id": "fake"}

    import backend.enterprise.tenants.domains as domains
    import backend.modules.communications.email_sender as email_sender
    import backend.modules.communications.onboarding_email as onboarding_email

    monkeypatch.setattr(email_sender, "send_resend_email", send)
    monkeypatch.setattr(
        onboarding_email,
        "resolve_onboarding_sender",
        lambda _session, _tenant: ResendSender(
            api_key="test-key", from_address="Lodge <noreply@example.test>", reply_to=None
        ),
    )
    monkeypatch.setattr(domains, "link_origin", lambda _tenant: "https://app.example.test")
    return sent


def test_ready_email_goes_once_to_the_requester_in_their_language(owner_engine, mail) -> None:
    with Session(owner_engine) as session:
        tenant_id, admin = _organization(session, locale="fr")
        run = _run(session, tenant_id, admin, archive_key=f"data-exports/{uuid.uuid4()}/a.zip")

        assert deliver_export_ready_emails(session) >= 1
        assert deliver_export_ready_emails(session) == 0

        session.refresh(run)
        assert run.notification == NOTIFICATION_SENT
        email = admin.email
    mine = [message for message in mail if message["to"] == email]
    assert len(mine) == 1
    assert "https://app.example.test/admin/billing-usage#data-export" in mine[0]["text"]
    assert mine[0]["text"].startswith("Bonjour Ada Injected: header,")
    assert "\n" not in mine[0]["subject"]


def test_ready_email_retries_after_a_provider_failure(owner_engine, mail, monkeypatch) -> None:
    import backend.modules.communications.email_sender as email_sender

    def refuse(**_message):
        raise EmailDeliveryError("provider down")

    with Session(owner_engine) as session:
        tenant_id, admin = _organization(session)
        run = _run(session, tenant_id, admin, archive_key=f"data-exports/{uuid.uuid4()}/a.zip")
        monkeypatch.setattr(email_sender, "send_resend_email", refuse)
        deliver_export_ready_emails(session)
        session.refresh(run)
        assert run.notification == NOTIFICATION_PENDING


def test_ready_email_is_marked_unavailable_without_a_sender(
    owner_engine, mail, monkeypatch
) -> None:
    import backend.modules.communications.onboarding_email as onboarding_email

    monkeypatch.setattr(onboarding_email, "resolve_onboarding_sender", lambda *_a: None)
    with Session(owner_engine) as session:
        tenant_id, admin = _organization(session)
        run = _run(session, tenant_id, admin, archive_key=f"data-exports/{uuid.uuid4()}/a.zip")
        deliver_export_ready_emails(session)
        session.refresh(run)
        assert run.notification == NOTIFICATION_UNAVAILABLE
        email = admin.email
    assert all(message["to"] != email for message in mail)


def test_every_supported_locale_has_export_copy() -> None:
    from backend.modules.tenants.locales import SUPPORTED_LOCALES

    for locale in SUPPORTED_LOCALES:
        copy = data_export_email.export_ready_copy(locale)
        rendered = copy.body.format(
            name="N", organization="O", url="https://u", expires="2026-12-20 10:00 UTC"
        )
        assert "https://u" in rendered and "2026-12-20" in rendered
        assert "—" not in rendered + copy.subject


def test_expiry_deletes_archives_and_leftover_uploads(owner_engine, tmp_path, monkeypatch) -> None:
    storage = LocalFilesystemBackend(tmp_path / "objects")
    monkeypatch.setattr(object_storage_package, "get_object_storage", lambda: storage)
    now = utcnow()
    with Session(owner_engine) as session:
        tenant_id, admin = _organization(session)
        expired = _run(session, tenant_id, admin, expires_at=now - timedelta(minutes=1))
        live = _run(session, tenant_id, admin, expires_at=now + timedelta(days=1))
        failed = _run(
            session,
            tenant_id,
            admin,
            status="failed",
            expires_at=None,
            completed_at=now - timedelta(hours=1),
        )
        keys = {}
        with tenant_scope(tenant_id):
            for run in (expired, live, failed):
                keys[run.id] = f"data-exports/{run.id}/{uuid.uuid4()}.zip"
                storage.put(keys[run.id], b"archive")
        for run in (expired, live):
            run.archive_key = keys[run.id]
            session.add(run)
        session.commit()

        expire_data_exports(session)

        for run in (expired, live, failed):
            session.refresh(run)
        assert expired.archive_key is None and expired.expired_at is not None
        assert live.archive_key == keys[live.id] and live.expired_at is None
        assert failed.expired_at is not None
    with tenant_scope(tenant_id):
        assert not storage.exists(keys[expired.id])
        assert not storage.exists(keys[failed.id])
        assert storage.exists(keys[live.id])
