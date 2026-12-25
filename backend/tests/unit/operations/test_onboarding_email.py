"""Sender resolution for auth/onboarding email."""

from __future__ import annotations

import uuid

import pytest

from backend.config import settings
from backend.core.auth.password_setup import absolute_password_setup_url
from backend.modules.communications.onboarding_email import resolve_onboarding_sender

pytestmark = pytest.mark.unit

TENANT_ID = uuid.UUID("00000000-0000-4000-8000-000000000042")


def _tenant_secrets(monkeypatch, values: dict[str, str]) -> None:
    import backend.modules.tenants.secrets as secrets_module

    monkeypatch.setattr(
        secrets_module,
        "get_secret",
        lambda session, *, tenant_id, key: values.get(key, ""),
    )


def _platform(monkeypatch, api_key: str = "", from_address: str = "") -> None:
    monkeypatch.setattr(settings, "platform_email_api_key", api_key)
    monkeypatch.setattr(settings, "platform_email_from_address", from_address)
    monkeypatch.setattr(settings, "platform_email_reply_to", "")


def test_tenant_integration_wins_over_platform_sender(db_session, monkeypatch) -> None:
    _tenant_secrets(
        monkeypatch,
        {
            "resend.api_key": "re_tenant_sentinel",
            "resend.from_address": "ops@tenant.test",
        },
    )
    _platform(monkeypatch, "re_platform_sentinel", "noreply@platform.test")

    sender = resolve_onboarding_sender(db_session, TENANT_ID)

    assert sender is not None
    assert sender.api_key == "re_tenant_sentinel"
    assert sender.from_address == "ops@tenant.test"


def test_platform_sender_used_when_tenant_unconfigured(db_session, monkeypatch) -> None:
    _tenant_secrets(monkeypatch, {})
    _platform(monkeypatch, "re_platform_sentinel", "noreply@platform.test")

    sender = resolve_onboarding_sender(db_session, TENANT_ID)

    assert sender is not None
    assert sender.api_key == "re_platform_sentinel"


def test_platform_sender_used_for_tenantless_users(db_session, monkeypatch) -> None:
    _platform(monkeypatch, "re_platform_sentinel", "noreply@platform.test")

    sender = resolve_onboarding_sender(db_session, None)

    assert sender is not None
    assert sender.api_key == "re_platform_sentinel"


def test_no_sender_when_nothing_configured(db_session, monkeypatch) -> None:
    _tenant_secrets(monkeypatch, {})
    _platform(monkeypatch)

    assert resolve_onboarding_sender(db_session, TENANT_ID) is None
    assert resolve_onboarding_sender(db_session, None) is None


def test_tenant_key_without_from_address_is_not_a_sender(db_session, monkeypatch) -> None:
    _tenant_secrets(monkeypatch, {"resend.api_key": "re_tenant_sentinel"})
    _platform(monkeypatch)

    assert resolve_onboarding_sender(db_session, TENANT_ID) is None


def test_password_setup_url_requires_frontend_url(monkeypatch) -> None:
    monkeypatch.setattr(settings, "frontend_url", "")
    assert absolute_password_setup_url("/set-password?token=x", tenant_id=None) is None

    monkeypatch.setattr(settings, "frontend_url", "https://lodge.test/")
    assert (
        absolute_password_setup_url("/set-password?token=x", tenant_id=None)
        == "https://lodge.test/set-password?token=x"
    )
