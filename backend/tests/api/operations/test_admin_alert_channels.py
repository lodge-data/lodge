"""Tests for /api/admin/alert-channels."""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


class FakePoster:
    def __init__(self, *, status_code: int | None = 200, error: str | None = None) -> None:
        self.status_code = status_code
        self.error = error
        self.calls: list[dict[str, Any]] = []

    def post(
        self,
        url: str,
        *,
        json_body: dict[str, Any],
        headers: dict[str, str],
        timeout: float,
    ) -> tuple[int | None, str | None]:
        self.calls.append(
            {
                "url": url,
                "json_body": json_body,
                "headers": headers,
                "timeout": timeout,
            }
        )
        return self.status_code, self.error


def _create_channel(admin_client: TestClient, **overrides: object) -> dict[str, Any]:
    payload: dict[str, object] = {
        "name": "PagerDuty",
        "url": "https://hooks.example.com/pagerduty",
        "enabled": True,
        "min_severity": "critical",
    }
    payload.update(overrides)
    response = admin_client.post("/api/admin/alert-channels", json=payload)
    assert response.status_code == 201, response.text
    return response.json()


class TestAdminAlertChannels:
    def test_admin_can_create_and_list(self, admin_client: TestClient) -> None:
        body = _create_channel(
            admin_client,
            name="e2e-probe",
            min_severity="warning",
            description="admin CRUD probe",
        )
        assert body["name"] == "e2e-probe"
        assert body["min_severity"] == "warning"
        assert body["has_auth_token"] is False

        listing = admin_client.get("/api/admin/alert-channels")
        assert listing.status_code == 200
        names = [channel["name"] for channel in listing.json()["channels"]]
        assert "e2e-probe" in names

    def test_create_never_returns_secret(self, admin_client: TestClient) -> None:
        body = _create_channel(
            admin_client,
            name="token-probe",
            auth_token="super-secret-routing-key",
            auth_header_name="X-Routing-Key",
        )

        assert body["has_auth_token"] is True
        assert "auth_token" not in body
        assert "super-secret-routing-key" not in str(body)

        listing = admin_client.get("/api/admin/alert-channels")
        assert "super-secret-routing-key" not in listing.text

    def test_patch_partial_update_leaves_token(self, admin_client: TestClient) -> None:
        channel = _create_channel(
            admin_client,
            name="patch-probe",
            auth_token="original-token",
        )

        response = admin_client.patch(
            f"/api/admin/alert-channels/{channel['id']}",
            json={"name": "renamed-patch-probe"},
        )

        assert response.status_code == 200, response.text
        assert response.json()["name"] == "renamed-patch-probe"
        assert response.json()["has_auth_token"] is True

    def test_patch_header_name_without_token_rotation(self, admin_client: TestClient) -> None:
        channel = _create_channel(
            admin_client,
            name="header-patch-probe",
            auth_token="original-token",
            auth_header_name="Authorization",
        )

        response = admin_client.patch(
            f"/api/admin/alert-channels/{channel['id']}",
            json={"auth_header_name": "X-Lodge-Test"},
        )

        assert response.status_code == 200, response.text
        assert response.json()["auth_header_name"] == "X-Lodge-Test"
        assert response.json()["has_auth_token"] is True

    def test_patch_auth_token_null_clears(self, admin_client: TestClient) -> None:
        channel = _create_channel(
            admin_client,
            name="clear-probe",
            auth_token="to-be-cleared",
        )

        response = admin_client.patch(
            f"/api/admin/alert-channels/{channel['id']}",
            json={"auth_token": None},
        )

        assert response.status_code == 200, response.text
        assert response.json()["has_auth_token"] is False

    def test_patch_description_null_clears(self, admin_client: TestClient) -> None:
        channel = _create_channel(
            admin_client,
            name="desc-probe",
            description="initial text to be cleared",
        )

        response = admin_client.patch(
            f"/api/admin/alert-channels/{channel['id']}",
            json={"description": None},
        )

        assert response.status_code == 200, response.text
        assert response.json()["description"] is None

    def test_rejects_private_ip_url(self, admin_client: TestClient) -> None:
        response = admin_client.post(
            "/api/admin/alert-channels",
            json={
                "name": "ssrf-probe",
                "url": "http://10.0.0.1/metadata",
            },
        )

        assert response.status_code == 400, response.text
        assert "private" in response.text.lower() or "loopback" in response.text.lower()

    def test_rejects_bad_severity(self, admin_client: TestClient) -> None:
        response = admin_client.post(
            "/api/admin/alert-channels",
            json={
                "name": "bad-sev",
                "url": "https://hooks.example.com/s",
                "min_severity": "catastrophic",
            },
        )

        assert response.status_code == 400, response.text

    def test_delete_removes_channel(self, admin_client: TestClient) -> None:
        channel = _create_channel(admin_client, name="delete-me")

        response = admin_client.delete(f"/api/admin/alert-channels/{channel['id']}")
        assert response.status_code == 204

        response = admin_client.delete(f"/api/admin/alert-channels/{channel['id']}")
        assert response.status_code == 404

    def test_patch_unknown_channel_404(self, admin_client: TestClient) -> None:
        response = admin_client.patch(
            f"/api/admin/alert-channels/{uuid.uuid4()}",
            json={"name": "never"},
        )

        assert response.status_code == 404

    def test_test_channel_records_last_delivery(
        self,
        admin_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        poster = FakePoster(status_code=202)
        monkeypatch.setattr(
            "backend.api.admin.communications.alert_channels.default_poster",
            lambda: poster,
        )
        channel = _create_channel(
            admin_client,
            name="test-channel",
            auth_token="routing-key",
            auth_header_name="X-Routing-Key",
        )

        response = admin_client.post(f"/api/admin/alert-channels/{channel['id']}/test")

        assert response.status_code == 200, response.text
        delivery = response.json()["delivery"]
        assert delivery["status_code"] == 202
        assert delivery["sent_at"] is not None
        assert delivery["error"] is None
        assert len(poster.calls) == 1
        assert poster.calls[0]["headers"]["X-Routing-Key"] == "routing-key"
        assert poster.calls[0]["json_body"]["title"] == "Lodge test alert"

        listing = admin_client.get("/api/admin/alert-channels")
        assert listing.status_code == 200
        listed = next(
            row for row in listing.json()["channels"] if row["id"] == channel["id"]
        )
        assert listed["last_delivery"]["id"] == delivery["id"]
        assert listed["last_delivery"]["status_code"] == 202

    def test_test_channel_records_failed_delivery(
        self,
        admin_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        poster = FakePoster(status_code=None, error="network: timeout")
        monkeypatch.setattr(
            "backend.api.admin.communications.alert_channels.default_poster",
            lambda: poster,
        )
        channel = _create_channel(admin_client, name="failed-test-channel")

        response = admin_client.post(f"/api/admin/alert-channels/{channel['id']}/test")

        assert response.status_code == 200, response.text
        delivery = response.json()["delivery"]
        assert delivery["status_code"] is None
        assert delivery["sent_at"] is None
        assert delivery["error"] == "network: timeout"

    def test_disabled_channel_cannot_send_test(
        self,
        admin_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        poster = FakePoster()
        monkeypatch.setattr(
            "backend.api.admin.communications.alert_channels.default_poster",
            lambda: poster,
        )
        channel = _create_channel(admin_client, name="disabled-test-channel", enabled=False)

        response = admin_client.post(f"/api/admin/alert-channels/{channel['id']}/test")

        assert response.status_code == 400
        assert "enable" in response.json()["detail"].lower()
        assert poster.calls == []
