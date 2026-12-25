"""Integration tests for /api/saved-searches (server-side store)."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient

pytestmark = pytest.mark.integration


class TestCRUD:
    def test_create_returns_201_with_payload(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/saved-searches",
            json={
                "name": "stale tagged",
                "q": "freshness:stale",
                "filters": {
                    "kinds": ["document"],
                    "project_ids": [],
                    "owner_ids": [],
                    "tags": ["pii"],
                    "glossary_terms": [],
                },
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["name"] == "stale tagged"
        assert body["q"] == "freshness:stale"
        assert body["filters"]["tags"] == ["pii"]

    def test_list_returns_caller_only(self, admin_client: TestClient) -> None:
        admin_client.post(
            "/api/saved-searches",
            json={"name": "list-probe", "q": "x", "filters": None},
        )
        res = admin_client.get("/api/saved-searches")
        assert res.status_code == 200
        names = [s["name"] for s in res.json()["items"]]
        assert "list-probe" in names

    def test_create_duplicate_name_returns_409(self, admin_client: TestClient) -> None:
        """A second save with the same name must 409 — frontend
        prompts for a fresh name rather than silently overwriting
        the user's existing bookmark."""
        admin_client.post(
            "/api/saved-searches",
            json={"name": "dup-probe", "q": "a", "filters": None},
        )
        res = admin_client.post(
            "/api/saved-searches",
            json={"name": "dup-probe", "q": "b", "filters": None},
        )
        assert res.status_code == 409, res.text

    def test_create_empty_name_returns_400(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/saved-searches",
            json={"name": "   ", "q": "x", "filters": None},
        )
        # Whitespace-only fails Pydantic min_length=1 → 422; if it
        # gets past pydantic the service-layer trim returns 400.
        # Both are acceptable rejections.
        assert res.status_code in (400, 422), res.text

    def test_create_unknown_kind_rejected(self, admin_client: TestClient) -> None:
        """``filters.kinds`` is bound to ``AssetKind`` so a bogus kind
        like ``"<script>"`` can't round-trip through JSONB and end up
        driving a stored-XSS or a malformed query when the alerts
        scheduler replays the saved search."""
        res = admin_client.post(
            "/api/saved-searches",
            json={
                "name": "bad-kind",
                "q": "",
                "filters": {
                    "kinds": ["<script>alert(1)</script>"],
                    "project_ids": [],
                    "owner_ids": [],
                    "tags": [],
                    "glossary_terms": [],
                },
            },
        )
        assert res.status_code == 422, res.text

    def test_patch_renames_and_updates_filters(self, admin_client: TestClient) -> None:
        c = admin_client.post(
            "/api/saved-searches",
            json={"name": "patch-probe", "q": "old", "filters": None},
        )
        sid = c.json()["id"]
        res = admin_client.patch(
            f"/api/saved-searches/{sid}",
            json={
                "name": "renamed",
                "q": "new",
                "filters": {
                    "kinds": ["datatable"],
                    "project_ids": [],
                    "owner_ids": [],
                    "tags": [],
                    "glossary_terms": [],
                },
            },
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["name"] == "renamed"
        assert body["q"] == "new"
        assert body["filters"]["kinds"] == ["datatable"]

    def test_patch_partial_leaves_other_fields(self, admin_client: TestClient) -> None:
        c = admin_client.post(
            "/api/saved-searches",
            json={"name": "partial-probe", "q": "keep-me", "filters": None},
        )
        sid = c.json()["id"]
        res = admin_client.patch(
            f"/api/saved-searches/{sid}",
            json={"name": "partial-renamed"},
        )
        assert res.status_code == 200
        assert res.json()["name"] == "partial-renamed"
        assert res.json()["q"] == "keep-me"  # unchanged

    def test_delete_removes_row(self, admin_client: TestClient) -> None:
        c = admin_client.post(
            "/api/saved-searches",
            json={"name": "del-probe", "q": "x", "filters": None},
        )
        sid = c.json()["id"]
        res = admin_client.delete(f"/api/saved-searches/{sid}")
        assert res.status_code == 204
        # 2nd delete is 404.
        again = admin_client.delete(f"/api/saved-searches/{sid}")
        assert again.status_code == 404

    def test_patch_missing_404(self, admin_client: TestClient) -> None:
        res = admin_client.patch(
            f"/api/saved-searches/{uuid.uuid4()}",
            json={"name": "ghost"},
        )
        assert res.status_code == 404

    def test_patch_rename_collision_returns_409(self, admin_client: TestClient) -> None:
        """Renaming saved-search B to a name that A already owns must
        409 — the IntegrityError on the PATCH path is a distinct
        code path from the POST collision and would otherwise crash
        with a raw 500."""
        admin_client.post(
            "/api/saved-searches",
            json={"name": "alpha", "q": "", "filters": None},
        )
        c = admin_client.post(
            "/api/saved-searches",
            json={"name": "beta", "q": "", "filters": None},
        )
        sid = c.json()["id"]
        res = admin_client.patch(
            f"/api/saved-searches/{sid}",
            json={"name": "alpha"},
        )
        assert res.status_code == 409, res.text

    def test_patch_explicit_null_filters_clears(self, admin_client: TestClient) -> None:
        """``PATCH {"filters": null}`` clears filters to ``{}`` —
        replace-not-merge means the user can wipe every filter on a
        saved search without deleting + recreating the row."""
        c = admin_client.post(
            "/api/saved-searches",
            json={
                "name": "clearable",
                "q": "x",
                "filters": {
                    "kinds": ["document"],
                    "project_ids": [],
                    "owner_ids": [],
                    "tags": ["pii"],
                    "glossary_terms": [],
                },
            },
        )
        sid = c.json()["id"]
        res = admin_client.patch(
            f"/api/saved-searches/{sid}",
            json={"filters": None},
        )
        assert res.status_code == 200, res.text
        assert res.json()["filters"] == {}


class TestAlertToggle:
    def test_create_defaults_alert_disabled(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/saved-searches",
            json={"name": "alert-default", "q": "x", "filters": None},
        )
        assert res.status_code == 201, res.text
        assert res.json()["alert_enabled"] is False
        assert res.json()["last_alert_at"] is None

    def test_patch_enables_alerts(self, admin_client: TestClient) -> None:
        c = admin_client.post(
            "/api/saved-searches",
            json={"name": "to-enable", "q": "x", "filters": None},
        )
        sid = c.json()["id"]
        res = admin_client.patch(
            f"/api/saved-searches/{sid}",
            json={"alert_enabled": True},
        )
        assert res.status_code == 200, res.text
        assert res.json()["alert_enabled"] is True

    def test_patch_disable_then_reenable_resets_seen_set(
        self, admin_client: TestClient, db_session
    ) -> None:
        """Toggling alerts OFF→ON must reset last_seen_asset_ids so
        the user isn't paged on the entire current match set the
        moment they re-enable. Without the reset, a user who turned
        alerts off during vacation and back on would get paged with
        every match accumulated during the off period."""
        from backend.models.search.saved_searches import SavedSearch

        c = admin_client.post(
            "/api/saved-searches",
            json={"name": "toggle-probe", "q": "x", "filters": None},
        )
        sid = c.json()["id"]
        # Pre-seed last_seen via direct DB write — the scheduler is
        # the only writer of this column in production.
        row = db_session.get(SavedSearch, uuid.UUID(sid))
        assert row is not None
        row.last_seen_asset_ids = ["dummy-id-1"]
        row.alert_enabled = True
        db_session.add(row)
        db_session.commit()
        # Off does NOT touch the seen-set.
        admin_client.patch(
            f"/api/saved-searches/{sid}",
            json={"alert_enabled": False},
        )
        db_session.refresh(row)
        assert row.last_seen_asset_ids == ["dummy-id-1"]
        # Off → On flips the reset.
        admin_client.patch(
            f"/api/saved-searches/{sid}",
            json={"alert_enabled": True},
        )
        db_session.refresh(row)
        assert row.last_seen_asset_ids == []


class TestOwnership:
    """Ownership tests can't request both admin_client and user_client
    in the same test because they share the underlying TestClient and
    headers overwrite. Seed the other-user's saved search directly
    via db_session so the user_client's auth is the only auth in
    play."""

    def test_other_users_search_invisible(
        self,
        user_client: TestClient,
        db_session,
        admin_user,
    ) -> None:
        """Saved searches are personal bookmarks. User B must not
        see user A's entries even if both are listed at the same
        endpoint. Regression guard: a missing ``WHERE user_id =``
        in the list query would expose every user's bookmarks
        to every other user."""
        from backend.models.search.saved_searches import SavedSearch

        db_session.add(
            SavedSearch(
                user_id=admin_user.id,
                name="admin-private",
                q="secret",
                filters={},
            )
        )
        db_session.commit()

        res = user_client.get("/api/saved-searches")
        assert res.status_code == 200, res.text
        names = [s["name"] for s in res.json()["items"]]
        assert "admin-private" not in names

    def test_other_users_search_returns_404_on_patch(
        self,
        user_client: TestClient,
        db_session,
        admin_user,
    ) -> None:
        """Even if user B knows the UUID of user A's saved search,
        patching it must return 404 (anti-enumeration). 403 would
        leak existence."""
        from backend.models.search.saved_searches import SavedSearch

        row = SavedSearch(
            user_id=admin_user.id,
            name="cross-user-probe",
            q="x",
            filters={},
        )
        db_session.add(row)
        db_session.commit()
        db_session.refresh(row)

        res = user_client.patch(f"/api/saved-searches/{row.id}", json={"name": "hijacked"})
        assert res.status_code == 404, res.text

    def test_other_users_search_returns_404_on_delete(
        self,
        user_client: TestClient,
        db_session,
        admin_user,
    ) -> None:
        from backend.models.search.saved_searches import SavedSearch

        row = SavedSearch(
            user_id=admin_user.id,
            name="cross-del-probe",
            q="x",
            filters={},
        )
        db_session.add(row)
        db_session.commit()
        db_session.refresh(row)

        res = user_client.delete(f"/api/saved-searches/{row.id}")
        assert res.status_code == 404, res.text


class TestAuth:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/saved-searches")
        assert res.status_code == 401
