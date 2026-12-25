"""Integration tests for /api/webhook-subscriptions."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.modules.webhooks import subscriptions_for_event

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


_SECRET = "sentinel-sixteen-chars-for-tests-only"
_URL = "https://example.com/hook"


def _create(
    admin_client: TestClient,
    *,
    name: str = "probe",
    url: str = _URL,
    secret: str = _SECRET,
    patterns: list[str] | None = None,
    enabled: bool = True,
    project_id: uuid.UUID | None = None,
) -> dict:
    body = {
        "name": name,
        "url": url,
        "secret": secret,
        "event_patterns": patterns or ["asset.archived"],
        "enabled": enabled,
    }
    if project_id is not None:
        body["project_id"] = str(project_id)
    res = admin_client.post("/api/webhook-subscriptions", json=body)
    assert res.status_code == 201, res.text
    return res.json()


class TestCreate:
    def test_happy_path(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        body = _create(admin_client, name="hook-1")
        assert body["name"] == "hook-1"
        assert body["url"] == _URL
        assert body["enabled"] is True
        assert body["event_patterns"] == ["asset.archived"]
        # Response model NEVER carries the secret; rotation is
        # the documented recovery path if operators lose it.
        assert "secret" not in body

    def test_rejects_bad_url(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/webhook-subscriptions",
            json={
                "name": "bad",
                "url": "ftp://example.com/hook",
                "secret": _SECRET,
                "event_patterns": ["asset.archived"],
            },
        )
        assert res.status_code == 422

    def test_rejects_short_secret(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/webhook-subscriptions",
            json={
                "name": "short",
                "url": _URL,
                "secret": "too-short",
                "event_patterns": ["asset.archived"],
            },
        )
        assert res.status_code == 422

    def test_rejects_empty_patterns(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/webhook-subscriptions",
            json={
                "name": "empty",
                "url": _URL,
                "secret": _SECRET,
                "event_patterns": [],
            },
        )
        assert res.status_code == 422

    def test_duplicate_returns_409(
        self,
        admin_client: TestClient,
    ) -> None:
        _create(admin_client, name="dup-a")
        res = admin_client.post(
            "/api/webhook-subscriptions",
            json={
                "name": "dup-b",
                "url": _URL,
                "secret": _SECRET,
                "event_patterns": ["asset.archived"],
            },
        )
        assert res.status_code == 409

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.post(
            "/api/webhook-subscriptions",
            json={
                "name": "should-fail",
                "url": _URL,
                "secret": _SECRET,
                "event_patterns": ["asset.*"],
            },
        )
        assert res.status_code in (401, 403)


class TestList:
    def test_event_type_catalog(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/webhook-subscriptions/event-types")
        assert res.status_code == 200
        body = res.json()
        values = {entry["value"] for entry in body["event_types"]}
        patterns = {entry["value"] for entry in body["pattern_suggestions"]}

        assert "asset.archive" in values
        assert "asset.archived" in values
        assert "document.ingested" in values
        assert "webhook.test" in values
        assert "asset.*" in patterns
        assert "asset.tag.*" in patterns

    def test_event_type_catalog_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/webhook-subscriptions/event-types")
        assert res.status_code in (401, 403)

    def test_list_returns_created(self, admin_client: TestClient) -> None:
        _create(admin_client, name="list-a")
        _create(admin_client, name="list-b", url="https://example.com/b")
        rows = admin_client.get("/api/webhook-subscriptions").json()
        names = {r["name"] for r in rows}
        assert {"list-a", "list-b"}.issubset(names)

    def test_enabled_only_filter(self, admin_client: TestClient) -> None:
        _create(admin_client, name="eo-active", url="https://example.com/eo-a")
        _create(
            admin_client,
            name="eo-disabled",
            url="https://example.com/eo-b",
            enabled=False,
        )
        rows = admin_client.get("/api/webhook-subscriptions?enabled_only=true").json()
        names = {r["name"] for r in rows}
        assert "eo-active" in names
        assert "eo-disabled" not in names


class TestPatch:
    def test_partial_update(self, admin_client: TestClient) -> None:
        body = _create(admin_client, name="patch-me")
        res = admin_client.patch(
            f"/api/webhook-subscriptions/{body['id']}",
            json={"enabled": False},
        )
        assert res.status_code == 200, res.text
        assert res.json()["enabled"] is False
        # Unchanged fields survive the partial update.
        assert res.json()["name"] == "patch-me"

    def test_patch_bad_url_422(self, admin_client: TestClient) -> None:
        body = _create(admin_client, name="patch-bad-url")
        res = admin_client.patch(
            f"/api/webhook-subscriptions/{body['id']}",
            json={"url": "not-a-url"},
        )
        assert res.status_code == 422

    def test_patch_missing_404(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            f"/api/webhook-subscriptions/{uuid.uuid4()}",
            json={"enabled": False},
        )
        assert res.status_code == 404


class TestDelete:
    def test_delete_removes_row(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        body = _create(admin_client, name="delete-me")
        res = admin_client.delete(f"/api/webhook-subscriptions/{body['id']}")
        assert res.status_code == 204
        assert (
            db_session.scalars(
                select(WebhookSubscription).where(WebhookSubscription.id == uuid.UUID(body["id"]))
            ).first()
            is None
        )

    def test_delete_missing_404(self, admin_client: TestClient) -> None:
        res = admin_client.delete(f"/api/webhook-subscriptions/{uuid.uuid4()}")
        assert res.status_code == 404


class TestSubscriptionsForEvent:
    def test_matches_wildcard(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        _create(admin_client, name="star-match", patterns=["asset.*"])
        matched = subscriptions_for_event(db_session, verb="asset.archived")
        names = {m.name for m in matched}
        assert "star-match" in names

    def test_global_subscription_matches_tenant_scoped_event(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        _create(admin_client, name="global-assets", patterns=["asset.*"])
        tenant_id = uuid.UUID("00000000-0000-4000-8000-000000000001")

        matched = subscriptions_for_event(
            db_session,
            verb="asset.created",
            tenant_id=tenant_id,
        )

        names = {m.name for m in matched}
        assert "global-assets" in names

    def test_skips_disabled(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        body = _create(
            admin_client,
            name="disabled-skip",
            url="https://example.com/disabled",
            patterns=["asset.*"],
        )
        admin_client.patch(
            f"/api/webhook-subscriptions/{body['id']}",
            json={"enabled": False},
        )
        matched = subscriptions_for_event(db_session, verb="asset.archived")
        names = {m.name for m in matched}
        assert "disabled-skip" not in names

    def test_scoped_sub_only_fires_for_its_project(
        self,
        admin_client: TestClient,
        db_session: Session,
        project,
    ) -> None:
        # Project-scoped sub: events for a different project_id
        # don't hit it, but the matching project's events do.
        # Uses the ``project`` fixture so the FK constraint is
        # satisfied.
        _create(
            admin_client,
            name="scoped",
            url="https://example.com/scoped",
            patterns=["project.*"],
            project_id=project.id,
        )
        matched_miss = subscriptions_for_event(
            db_session, verb="project.renamed", project_id=uuid.uuid4(), tenant_id=project.tenant_id
        )
        matched_hit = subscriptions_for_event(
            db_session, verb="project.renamed", project_id=project.id, tenant_id=project.tenant_id
        )
        miss_names = {m.name for m in matched_miss}
        hit_names = {m.name for m in matched_hit}
        assert "scoped" not in miss_names
        assert "scoped" in hit_names


class TestSubscribersMustReadWhatTheyStream:
    """``tenant.integration.manage`` is grantable without project access; a
    subscription must not become a feed of activity its creator cannot read."""

    @pytest.fixture
    def integration_only(self, monkeypatch: pytest.MonkeyPatch) -> None:
        import backend.core.authz.tenant_capabilities as tenant_capabilities

        monkeypatch.setattr(
            tenant_capabilities,
            "caller_tenant_capabilities",
            lambda user, tenant_id=None: frozenset({"tenant.integration.manage"}),
        )

    def test_a_non_administrator_cannot_subscribe_tenant_wide(
        self, user_client: TestClient, integration_only: None
    ) -> None:
        res = user_client.post(
            "/api/webhook-subscriptions",
            json={
                "name": "everything",
                "url": _URL,
                "secret": _SECRET,
                "event_patterns": ["asset.archived"],
            },
        )
        assert res.status_code == 403, res.text

    def test_a_non_administrator_cannot_subscribe_to_a_project_they_cannot_read(
        self, user_client: TestClient, integration_only: None, project
    ) -> None:
        res = user_client.post(
            "/api/webhook-subscriptions",
            json={
                "name": "someone-elses-project",
                "url": _URL,
                "secret": _SECRET,
                "event_patterns": ["asset.archived"],
                "project_id": str(project.id),
            },
        )
        assert res.status_code == 404, res.text
