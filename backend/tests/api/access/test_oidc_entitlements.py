"""OIDC deployment entitlement gates."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient

from backend.config import settings

pytestmark = pytest.mark.integration


def test_oidc_config_hidden_when_sso_not_entitled(
    client: TestClient,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "entitlement_sso_enabled", False)
    monkeypatch.setattr(settings, "oidc_enabled", True)

    resp = client.get("/api/auth/oidc/config")

    assert resp.status_code == 200
    assert resp.json() == {
        "oidc_enabled": False,
        "provider_name": None,
        "microsoft_enabled": False,
        "google_enabled": False,
    }


def test_oidc_authorize_rejected_when_sso_not_entitled(
    client: TestClient,
    monkeypatch,
) -> None:
    monkeypatch.setattr(settings, "entitlement_sso_enabled", False)
    monkeypatch.setattr(settings, "oidc_enabled", True)

    resp = client.get("/api/auth/oidc/authorize", follow_redirects=False)

    assert resp.status_code == 403
    assert "SSO add-on" in resp.json()["detail"]


@pytest.mark.parametrize("sso_entitled", [False, True])
def test_personal_sign_ins_are_offered_when_set_up_whatever_the_sso_entitlement(
    client: TestClient,
    monkeypatch,
    sso_entitled: bool,
) -> None:
    monkeypatch.setattr(settings, "entitlement_sso_enabled", sso_entitled)
    monkeypatch.setattr(settings, "oidc_enabled", False)
    monkeypatch.setattr(settings, "google_signin_client_id", "google-client")
    monkeypatch.setattr(settings, "google_signin_client_secret", "google-secret")
    monkeypatch.setattr(settings, "microsoft_signin_client_id", "")

    body = client.get("/api/auth/oidc/config").json()

    assert body["google_enabled"] is True
    assert body["microsoft_enabled"] is False

    monkeypatch.setattr(settings, "google_signin_client_secret", "")
    assert client.get("/api/auth/oidc/config").json()["google_enabled"] is False
