"""Integration + unit tests for the tenant model."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.access.users import User
from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.service import (
    DuplicateTenantError,
    IllegalTenantTransitionError,
    TenantNotFoundError,
    create_tenant,
    get_tenant_by_id,
    get_tenant_by_slug,
    list_tenants,
    set_tenant_status,
    update_tenant_metadata,
)

pytestmark = pytest.mark.integration


class TestCreateTenant:
    def test_create_persists_row(self, db_session: Session) -> None:
        # TenantSettings validation is wired into create_tenant.
        # Use a typed-known key so the test exercises the validator
        # round-trip rather than relying on the legacy free-form
        # storage that was since deprecated.
        tenant = create_tenant(
            db_session,
            name="Acme Corp",
            slug="acme",
            display_name="Acme",
            settings={"description": "Acme research lab"},
        )
        db_session.commit()
        db_session.refresh(tenant)
        assert tenant.id is not None
        assert tenant.name == "Acme Corp"
        assert tenant.slug == "acme"
        assert tenant.status == "active"
        assert tenant.settings_json == {"description": "Acme research lab"}
        assert tenant.deleted_at is None

    def test_create_dup_name_409(self, db_session: Session) -> None:
        create_tenant(db_session, name="Same Name", slug="slug-one")
        db_session.commit()
        with pytest.raises(DuplicateTenantError):
            create_tenant(db_session, name="Same Name", slug="slug-two")

    def test_create_dup_slug_409(self, db_session: Session) -> None:
        create_tenant(db_session, name="First", slug="dup-slug")
        db_session.commit()
        with pytest.raises(DuplicateTenantError):
            create_tenant(db_session, name="Second", slug="dup-slug")

    def test_soft_deleted_releases_name_and_slug(self, db_session: Session) -> None:
        """The partial unique indexes are scoped to non-deleted
        rows. After a soft-delete the name + slug should be
        reusable."""
        first = create_tenant(db_session, name="ReUsable", slug="reusable")
        db_session.commit()
        set_tenant_status(db_session, first.id, "deleted")
        db_session.commit()
        # Now (name, slug) should be reusable.
        second = create_tenant(db_session, name="ReUsable", slug="reusable")
        db_session.commit()
        assert second.id != first.id
        assert second.status == "active"


class TestStateMachine:
    def test_active_to_suspended_to_active(self, db_session: Session) -> None:
        t = create_tenant(db_session, name="Flip", slug="flip")
        db_session.commit()
        suspended = set_tenant_status(db_session, t.id, "suspended")
        db_session.commit()
        assert suspended.status == "suspended"
        restored = set_tenant_status(db_session, t.id, "active")
        db_session.commit()
        assert restored.status == "active"

    def test_active_to_deleted_terminal(self, db_session: Session) -> None:
        t = create_tenant(db_session, name="Term", slug="term")
        db_session.commit()
        deleted = set_tenant_status(db_session, t.id, "deleted")
        db_session.commit()
        assert deleted.status == "deleted"
        assert deleted.deleted_at is not None
        # deleted -> any other status MUST be rejected.
        with pytest.raises(IllegalTenantTransitionError):
            set_tenant_status(db_session, t.id, "active")
        with pytest.raises(IllegalTenantTransitionError):
            set_tenant_status(db_session, t.id, "suspended")

    def test_idempotent_same_status_noop(self, db_session: Session) -> None:
        """Setting the current status is a no-op (no event) so
        a defensive admin who clicks 'Suspend' twice doesn't
        get a 409."""
        t = create_tenant(db_session, name="NoOp", slug="noop")
        db_session.commit()
        again = set_tenant_status(db_session, t.id, "active")
        # Same row, same status, no transition.
        assert again.status == "active"

    def test_unknown_tenant_404_in_service(self, db_session: Session) -> None:
        with pytest.raises(TenantNotFoundError):
            set_tenant_status(db_session, uuid.uuid4(), "suspended")


class TestReaders:
    def test_get_by_id_filters_soft_deleted(self, db_session: Session) -> None:
        t = create_tenant(db_session, name="GhB", slug="ghb")
        db_session.commit()
        set_tenant_status(db_session, t.id, "deleted")
        db_session.commit()
        # Default: deleted tenant is invisible.
        assert get_tenant_by_id(db_session, t.id) is None
        # include_deleted=True surfaces the tombstone.
        assert get_tenant_by_id(db_session, t.id, include_deleted=True) is not None

    def test_get_by_slug_filters_soft_deleted(self, db_session: Session) -> None:
        t = create_tenant(db_session, name="GhBy", slug="ghby")
        db_session.commit()
        set_tenant_status(db_session, t.id, "deleted")
        db_session.commit()
        assert get_tenant_by_slug(db_session, "ghby") is None
        assert get_tenant_by_slug(db_session, "ghby", include_deleted=True) is not None

    def test_list_filters_status(self, db_session: Session) -> None:
        a = create_tenant(db_session, name="Active1", slug="active1")
        b = create_tenant(db_session, name="Suspended1", slug="suspended1")
        db_session.commit()
        set_tenant_status(db_session, b.id, "suspended")
        db_session.commit()
        active_only = list_tenants(db_session, status_filter="active")
        active_ids = {t.id for t in active_only}
        assert a.id in active_ids
        assert b.id not in active_ids

    def test_list_pagination(self, db_session: Session) -> None:
        for i in range(5):
            create_tenant(db_session, name=f"Page{i}", slug=f"page-{i}")
        db_session.commit()
        page = list_tenants(db_session, limit=2, offset=0)
        assert len(page) == 2


class TestUpdate:
    def test_update_metadata_persists(self, db_session: Session) -> None:
        t = create_tenant(db_session, name="Old", slug="old")
        db_session.commit()
        updated = update_tenant_metadata(
            db_session,
            t.id,
            name="New",
            display_name="New Inc.",
            settings={"max_users": 100},
        )
        db_session.commit()
        db_session.refresh(updated)
        assert updated.name == "New"
        assert updated.display_name == "New Inc."
        assert updated.settings_json == {"max_users": 100}

    def test_update_no_op_when_unchanged(self, db_session: Session) -> None:
        t = create_tenant(db_session, name="Same", slug="same")
        db_session.commit()
        updated_at_before = t.updated_at
        # Pass exactly the existing values — should be a no-op.
        result = update_tenant_metadata(
            db_session,
            t.id,
            name="Same",
            display_name=None,  # absent in PATCH
            settings=None,  # absent in PATCH
        )
        # Same row returned, updated_at unchanged.
        assert result.id == t.id
        # SQLAlchemy's onupdate fires on flush only when values
        # actually changed; the no-op path doesn't flush.
        assert result.updated_at == updated_at_before

    def test_update_rename_collision_409(self, db_session: Session) -> None:
        create_tenant(db_session, name="A", slug="a")
        b = create_tenant(db_session, name="B", slug="b")
        db_session.commit()
        # Renaming b to "A" collides with the first tenant.
        with pytest.raises(DuplicateTenantError):
            update_tenant_metadata(db_session, b.id, name="A")


class TestEndpoints:
    """HTTP-roundtrip tests via admin_client. Mirror the
    async_redis fixture pattern — async_redis fixture
    requested explicitly so the auth-path Redis revocation
    check is patched to fakeredis on each test's loop."""

    def test_create_201(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        res = admin_client.post(
            "/api/admin/tenants",
            json={
                "name": "API Test",
                "slug": "api-test",
                "display_name": "API",
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["slug"] == "api-test"
        assert body["status"] == "active"

    @pytest.mark.parametrize(
        "bad_slug",
        [
            "Has Spaces",  # space (case is normalized by .lower(), so
            # the rejection here is for the space)
            "trailing-",  # trailing hyphen — invalid DNS label
            "-leading",  # leading hyphen
            "with.dot",  # dot — not in alphanumeric+hyphen set
            "with/slash",  # slash
            "",  # empty
        ],
    )
    def test_create_bad_slug_422(
        self,
        admin_client: TestClient,
        async_redis,
        bad_slug: str,
    ) -> None:
        """Reject slugs that aren't RFC-1123 DNS-label-safe.
        Trailing hyphen specifically would break a later
        subdomain-routing feature."""
        res = admin_client.post(
            "/api/admin/tenants",
            json={"name": "Bad", "slug": bad_slug},
        )
        assert res.status_code == 422

    def test_slug_case_normalized(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        """Slug validator lowercases the input — operator
        typing 'AcmeOrg' lands as 'acmeorg'. Pin this so the
        normalization isn't accidentally removed in a future
        validator refactor."""
        res = admin_client.post(
            "/api/admin/tenants",
            json={"name": "Mixed Case", "slug": "MixedCase"},
        )
        assert res.status_code == 201, res.text
        assert res.json()["slug"] == "mixedcase"

    def test_create_dup_409(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        admin_client.post(
            "/api/admin/tenants",
            json={"name": "Dup", "slug": "dup-tenant"},
        )
        res = admin_client.post(
            "/api/admin/tenants",
            json={"name": "Dup", "slug": "dup-tenant"},
        )
        assert res.status_code == 409

    def test_get_unknown_404(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        res = admin_client.get(f"/api/admin/tenants/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_suspend_then_restore(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        created = admin_client.post(
            "/api/admin/tenants",
            json={"name": "Cycle", "slug": "cycle-tenant"},
        ).json()
        tid = created["id"]
        s_res = admin_client.post(f"/api/admin/tenants/{tid}/suspend")
        assert s_res.status_code == 200
        assert s_res.json()["status"] == "suspended"
        r_res = admin_client.post(f"/api/admin/tenants/{tid}/restore")
        assert r_res.status_code == 200
        assert r_res.json()["status"] == "active"

    def test_delete_then_get_404(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        """Soft-delete makes the tenant invisible to the
        non-include_deleted reads — the GET endpoint correctly
        404s on a tombstone."""
        created = admin_client.post(
            "/api/admin/tenants",
            json={"name": "ToDelete", "slug": "to-delete"},
        ).json()
        tid = created["id"]
        del_res = admin_client.delete(f"/api/admin/tenants/{tid}")
        assert del_res.status_code == 200
        assert del_res.json()["status"] == "deleted"
        # GET with default filter should now 404.
        get_res = admin_client.get(f"/api/admin/tenants/{tid}")
        assert get_res.status_code == 404
        # List with include_deleted=true should still see it.
        list_res = admin_client.get("/api/admin/tenants?include_deleted=true")
        assert list_res.status_code == 200
        ids = {t["id"] for t in list_res.json()}
        assert tid in ids

    def test_delete_terminal_409_on_subsequent_flips(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        created = admin_client.post(
            "/api/admin/tenants",
            json={"name": "Term", "slug": "term-tenant"},
        ).json()
        tid = created["id"]
        admin_client.delete(f"/api/admin/tenants/{tid}")
        # Subsequent suspend / restore must 409.
        s_res = admin_client.post(f"/api/admin/tenants/{tid}/suspend")
        assert s_res.status_code == 409
        r_res = admin_client.post(f"/api/admin/tenants/{tid}/restore")
        assert r_res.status_code == 409

    def test_patch_rename(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        created = admin_client.post(
            "/api/admin/tenants",
            json={"name": "OldName", "slug": "rename-me"},
        ).json()
        res = admin_client.patch(
            f"/api/admin/tenants/{created['id']}",
            json={"name": "NewName", "display_name": "New Name Inc."},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        assert body["name"] == "NewName"
        assert body["display_name"] == "New Name Inc."
        # Slug NOT mutable via PATCH.
        assert body["slug"] == "rename-me"

    def test_list_status_filter_validates(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        res = admin_client.get("/api/admin/tenants?status_filter=bogus")
        assert res.status_code == 400

    def test_non_admin_rejected(
        self,
        user_client: TestClient,
        async_redis,
    ) -> None:
        res = user_client.get("/api/admin/tenants")
        assert res.status_code in (401, 403)


class TestSettingsEndpoints:
    """Typed-settings GET/PUT + validator wired into PATCH."""

    def _create(self, admin_client: TestClient, slug: str = "settings-tenant") -> str:
        res = admin_client.post(
            "/api/admin/tenants",
            json={"name": "Settings Tenant", "slug": slug},
        )
        assert res.status_code == 201, res.text
        return res.json()["id"]

    def test_get_settings_returns_typed_defaults(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "get-default")
        res = admin_client.get(f"/api/admin/tenants/{tid}/settings")
        assert res.status_code == 200, res.text
        body = res.json()
        from backend.modules.tenants.settings import TenantSettings

        assert body == TenantSettings().model_dump(mode="json")

    def test_put_settings_round_trips(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "put-roundtrip")
        payload = {
            "branding": None,
            "description": "research lab",
            "max_users": 25,
            "max_projects": 5,
            "max_storage_gb": 100,
            "feature_flags": {"x.beta": True, "y.legacy": False},
        }
        from backend.modules.tenants.settings import TenantSettings

        expected = TenantSettings.model_validate(payload).model_dump(mode="json")
        res = admin_client.put(
            f"/api/admin/tenants/{tid}/settings",
            json=payload,
        )
        assert res.status_code == 200, res.text
        assert res.json() == expected
        # GET should agree.
        re_read = admin_client.get(f"/api/admin/tenants/{tid}/settings")
        assert re_read.json() == expected

    def test_put_empty_clears_settings(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "put-clear")
        # Set then clear.
        admin_client.put(
            f"/api/admin/tenants/{tid}/settings",
            json={"max_users": 10},
        )
        res = admin_client.put(f"/api/admin/tenants/{tid}/settings", json={})
        assert res.status_code == 200, res.text
        assert res.json()["max_users"] is None

    def test_put_unknown_key_rejected(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "put-bogus")
        res = admin_client.put(
            f"/api/admin/tenants/{tid}/settings",
            json={"future_key_that_doesnt_exist": "stuff"},
        )
        assert res.status_code == 422

    def test_put_negative_quota_rejected(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "put-neg")
        res = admin_client.put(
            f"/api/admin/tenants/{tid}/settings",
            json={"max_users": -1},
        )
        assert res.status_code == 422

    def test_put_malformed_flag_name_rejected(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "put-bad-flag")
        res = admin_client.put(
            f"/api/admin/tenants/{tid}/settings",
            json={"feature_flags": {"BAD-NAME": True}},
        )
        assert res.status_code == 422

    def test_patch_with_unknown_settings_key_returns_422(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        # The same TenantSettings validator is wired into the
        # PATCH endpoint. Bogus settings via PATCH return 422 with
        # the same FastAPI-native list shape as the dedicated PUT
        # path so tooling can introspect both endpoints uniformly.
        tid = self._create(admin_client, "patch-bogus")
        res = admin_client.patch(
            f"/api/admin/tenants/{tid}",
            json={"settings": {"unknown_key": True}},
        )
        assert res.status_code == 422
        body = res.json()
        assert isinstance(body["detail"], list)
        assert any(err.get("type") == "extra_forbidden" for err in body["detail"])

    def test_get_settings_404_on_unknown(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        bogus = uuid.uuid4()
        res = admin_client.get(f"/api/admin/tenants/{bogus}/settings")
        assert res.status_code == 404

    def test_settings_endpoints_admin_only(
        self,
        user_client: TestClient,
        db_session: Session,
        async_redis,
    ) -> None:
        # admin_client and user_client share one TestClient; mixing
        # them in the same test clobbers headers. Seed via the
        # session and verify the user-scoped client gets rejected
        # whether or not the tenant exists.
        tenant = create_tenant(db_session, name="Perm Check", slug="perm-check")
        db_session.commit()
        res = user_client.get(f"/api/admin/tenants/{tenant.id}/settings")
        assert res.status_code in (401, 403)
        res = user_client.put(
            f"/api/admin/tenants/{tenant.id}/settings",
            json={"max_users": 1},
        )
        assert res.status_code in (401, 403)


class TestSecretsEndpoints:
    """Per-tenant encrypted secrets store."""

    def _create(self, admin_client: TestClient, slug: str = "secrets-tenant") -> str:
        res = admin_client.post(
            "/api/admin/tenants",
            json={"name": "Secrets Tenant", "slug": slug},
        )
        assert res.status_code == 201, res.text
        return res.json()["id"]

    def test_set_returns_metadata_no_plaintext(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "set-meta")
        plaintext = "my-very-secret-passphrase-9c7a"
        res = admin_client.put(
            f"/api/admin/tenants/{tid}/secrets/oidc.client_secret",
            json={"value": plaintext},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        # Defense-in-depth: plaintext MUST NOT appear anywhere in the
        # response, even as a debug echo.
        assert plaintext not in res.text
        # Metadata fields present.
        assert body["key"] == "oidc.client_secret"
        assert "last_rotated_at" in body
        assert "id" in body
        # Ciphertext / value MUST NOT appear in the response shape.
        assert "ciphertext" not in body
        assert "value" not in body

    def test_list_returns_keys_no_values(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "list-keys")
        admin_client.put(
            f"/api/admin/tenants/{tid}/secrets/a.b",
            json={"value": "value-a"},
        )
        admin_client.put(
            f"/api/admin/tenants/{tid}/secrets/x.y",
            json={"value": "value-x"},
        )
        res = admin_client.get(f"/api/admin/tenants/{tid}/secrets")
        assert res.status_code == 200, res.text
        body = res.json()
        assert [r["key"] for r in body] == ["a.b", "x.y"]
        for row in body:
            assert "ciphertext" not in row
            assert "value" not in row
        # And neither plaintext appears anywhere in the response.
        assert "value-a" not in res.text
        assert "value-x" not in res.text

    def test_rotation_via_repeat_put(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "rotate-put")
        first = admin_client.put(
            f"/api/admin/tenants/{tid}/secrets/api.token",
            json={"value": "old"},
        ).json()
        second = admin_client.put(
            f"/api/admin/tenants/{tid}/secrets/api.token",
            json={"value": "new"},
        ).json()
        # Same id (PUT-on-existing-key is rotation, not new row).
        assert first["id"] == second["id"]
        # last_rotated_at advanced (or at minimum stayed the same on
        # a fast same-millisecond rotation).
        assert second["last_rotated_at"] >= first["last_rotated_at"]

    def test_delete_idempotent_returns_204(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "delete-idem")
        admin_client.put(
            f"/api/admin/tenants/{tid}/secrets/del.me",
            json={"value": "value"},
        )
        res = admin_client.delete(f"/api/admin/tenants/{tid}/secrets/del.me")
        assert res.status_code == 204
        # Double-delete is also 204 — no presence oracle.
        res2 = admin_client.delete(f"/api/admin/tenants/{tid}/secrets/del.me")
        assert res2.status_code == 204
        listing = admin_client.get(f"/api/admin/tenants/{tid}/secrets").json()
        assert "del.me" not in {r["key"] for r in listing}

    def test_set_unknown_tenant_404(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        bogus = uuid.uuid4()
        res = admin_client.put(
            f"/api/admin/tenants/{bogus}/secrets/any.key",
            json={"value": "irrelevant"},
        )
        assert res.status_code == 404

    def test_delete_soft_deleted_tenant_still_204(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        # /security regression: DELETE-on-soft-deleted-tenant must
        # return 204 (same as DELETE-on-active-with-no-key) so an
        # admin who knows a key name can't probe whether the parent
        # tenant is soft-deleted by comparing 404 vs 204.
        tid = self._create(admin_client, "soft-del-secrets")
        admin_client.put(
            f"/api/admin/tenants/{tid}/secrets/will.vanish",
            json={"value": "v"},
        )
        # Soft-delete the parent tenant.
        admin_client.delete(f"/api/admin/tenants/{tid}")
        res = admin_client.delete(f"/api/admin/tenants/{tid}/secrets/will.vanish")
        assert res.status_code == 204
        # And a DELETE on a different (never-existed) key is also 204.
        res2 = admin_client.delete(f"/api/admin/tenants/{tid}/secrets/never.was")
        assert res2.status_code == 204

    def test_set_malformed_key_422(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "bad-key")
        # Trailing dot — caught by the same key-validation regex.
        res = admin_client.put(
            f"/api/admin/tenants/{tid}/secrets/trailing.",
            json={"value": "x"},
        )
        assert res.status_code == 422

    def test_set_oversized_value_422(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        tid = self._create(admin_client, "big-val")
        res = admin_client.put(
            f"/api/admin/tenants/{tid}/secrets/big.value",
            json={"value": "x" * 5000},
        )
        assert res.status_code == 422

    def test_endpoints_admin_only(
        self,
        user_client: TestClient,
        db_session: Session,
        async_redis,
    ) -> None:
        tenant = create_tenant(db_session, name="Perm S", slug="perm-secrets")
        db_session.commit()
        res = user_client.get(f"/api/admin/tenants/{tenant.id}/secrets")
        assert res.status_code in (401, 403)
        res = user_client.put(
            f"/api/admin/tenants/{tenant.id}/secrets/some.key",
            json={"value": "v"},
        )
        assert res.status_code in (401, 403)
        res = user_client.delete(f"/api/admin/tenants/{tenant.id}/secrets/some.key")
        assert res.status_code in (401, 403)


class TestModelShape:
    def test_tenant_inherits_no_tenant_mixin(self) -> None:
        """Pin the deliberate non-inheritance so a future
        autogenerate run can't accidentally add tenant_id to
        the tenants table itself (a self-reference would be
        nonsensical)."""
        assert "tenant_id" not in Tenant.model_fields, (
            "Tenant must NOT carry its own tenant_id column — that would be "
            "a self-referential mess. If TenantMixin was added recently, "
            "remove it from the Tenant class hierarchy."
        )


class TestTenantHealthEndpoint:
    """Post-provisioning health checks. The aggregate
    report distinguishes ``ok`` (clean), ``warn`` (functional but
    operator should look), and ``fail`` (broken). Per-check
    messages double as remediation pointers for the operator
    runbook."""

    def test_freshly_created_tenant_warns_on_unconfigured_state(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        """A tenant created via the bare-minimum endpoint has no
        branding, no OIDC, no projects, no admin members — every
        post-provisioning step is incomplete. The report should
        surface ALL of them as warnings (none as fail) so the
        operator's runbook walks through the gaps."""
        tenant = create_tenant(db_session, name="Health-Fresh", slug="health-fresh")
        db_session.commit()

        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/health")
        assert res.status_code == 200
        body = res.json()
        assert body["overall"] == "warn"
        names = {c["name"]: c for c in body["checks"]}
        assert names["status"]["status"] == "ok"  # active tenant
        assert names["settings"]["status"] == "ok"  # empty dict validates
        assert names["branding"]["status"] == "warn"
        assert names["auth"]["status"] == "warn"
        assert names["projects"]["status"] == "warn"
        assert names["admin_membership"]["status"] == "warn"
        # Each warning carries the remediation API endpoint so the
        # operator runbook is self-describing.
        assert "/api/admin/tenant/branding" in names["branding"]["message"]
        assert "/api/admin/tenant-oidc" in names["auth"]["message"]

    def test_soft_deleted_tenant_returns_fail_overall(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        """A deleted tenant is structurally broken until restored.
        Surface fail (not warn) so the operator knows the tenant
        won't accept any further setup steps without restore."""
        tenant = create_tenant(db_session, name="Health-Deleted", slug="health-deleted")
        db_session.commit()
        set_tenant_status(db_session, tenant.id, "deleted")
        db_session.commit()

        res = admin_client.get(f"/api/admin/tenants/{tenant.id}/health")
        assert res.status_code == 200
        body = res.json()
        assert body["overall"] == "fail"
        status_check = next(c for c in body["checks"] if c["name"] == "status")
        assert status_check["status"] == "fail"
        assert "soft-deleted" in status_check["message"].lower()

    def test_unknown_tenant_returns_exists_fail(self, admin_client: TestClient) -> None:
        bogus = uuid.uuid4()
        res = admin_client.get(f"/api/admin/tenants/{bogus}/health")
        # 200 with overall=fail rather than 404: the report itself
        # is the answer to the operator's question, even when the
        # tenant doesn't exist. Returning 404 would lose the
        # structured exists-check signal.
        assert res.status_code == 200
        body = res.json()
        assert body["overall"] == "fail"
        assert body["checks"][0]["name"] == "exists"

    def test_non_admin_cannot_access_health_endpoint(
        self, user_client: TestClient, db_session: Session
    ) -> None:
        tenant = create_tenant(db_session, name="Health-Auth", slug="health-auth")
        db_session.commit()
        res = user_client.get(f"/api/admin/tenants/{tenant.id}/health")
        assert res.status_code in (401, 403)


class TestTenantOnboardingEndpoint:
    """One-shot SaaS onboarding. The endpoint runs the
    provisioning sequence in order and returns the health
    report so the operator confirms the result.

    Tenant + admin + project form a single core transaction: if
    the admin or project step fails, the tenant flush is rolled
    back so the slug is freed for retry. Branding and OIDC commit
    independently — a failure on either does NOT roll the tenant
    back; the operator retries those individually.
    """

    def test_minimal_payload_creates_tenant_only_and_warns(self, admin_client: TestClient) -> None:
        """A payload with only name+slug runs just step 1; everything
        else is skipped, and the embedded health report surfaces all
        the unconfigured warnings (matching the freshly-created
        tenant health case)."""
        res = admin_client.post(
            "/api/admin/tenants/onboard",
            json={"name": "Onboard-Min", "slug": "onboard-min"},
        )
        assert res.status_code == 201
        body = res.json()
        steps = {s["name"]: s for s in body["steps"]}
        assert steps["tenant"]["status"] == "ok"
        assert steps["admin_user"]["status"] == "skipped"
        assert steps["project"]["status"] == "skipped"
        assert steps["branding"]["status"] == "skipped"
        assert steps["oidc"]["status"] == "skipped"
        # Health report embedded inline.
        assert body["health"]["overall"] == "warn"
        assert body["health"]["tenant_id"] == body["tenant_id"]

    def test_full_payload_lands_in_health_ok(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        """Every onboarding spec provided — the result lands in
        overall=ok with all 5 steps marked ok."""
        admin_email = f"admin-{uuid.uuid4().hex[:6]}@onboard-full.test"
        res = admin_client.post(
            "/api/admin/tenants/onboard",
            json={
                "name": "Onboard-Full",
                "slug": "onboard-full",
                "display_name": "Onboard Full Org",
                "admin": {
                    "email": admin_email,
                    "display_name": "First Admin",
                    "password": "supersecret123",
                },
                "project": {
                    "name": "Initial Study",
                    "description": "Bootstrap project for the org.",
                },
                "branding": {
                    "display_name": "Onboard Full Org",
                    "logo_url": "https://cdn.example.test/logo.svg",
                    "primary_color": "#0ea5e9",
                    "default_locale": "en",
                },
                "oidc": {
                    "provider_url": "https://idp.example.test",
                    "client_id": "lodge-onboard",
                    "client_secret": "shhh",
                    "enabled": True,
                },
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        steps = {s["name"]: s for s in body["steps"]}
        for step in ("tenant", "admin_user", "project", "branding", "oidc"):
            assert steps[step]["status"] == "ok", f"step {step} did not land ok: {steps[step]}"
        # The health report should land all-green.
        names = {c["name"]: c for c in body["health"]["checks"]}
        assert names["status"]["status"] == "ok"
        assert names["branding"]["status"] == "ok"
        assert names["auth"]["status"] == "ok"
        assert names["projects"]["status"] == "ok"
        assert names["admin_membership"]["status"] == "ok"
        assert body["health"]["overall"] == "ok"
        onboarded_admin = db_session.exec(select(User).where(User.email == admin_email)).one()
        assert str(onboarded_admin.tenant_id) == body["tenant_id"]
        assert onboarded_admin.is_admin is True

    def test_duplicate_slug_returns_409(self, admin_client: TestClient) -> None:
        """Slug collisions surface as 409 (the same shape the bare
        create_tenant_endpoint uses) — duplicate-tenant is the one
        case where tenant creation can't proceed and the orchestrator
        cannot meaningfully report a partial result."""
        first = admin_client.post(
            "/api/admin/tenants/onboard",
            json={"name": "Onboard-Dup-A", "slug": "onboard-dup"},
        )
        assert first.status_code == 201
        second = admin_client.post(
            "/api/admin/tenants/onboard",
            json={"name": "Onboard-Dup-B", "slug": "onboard-dup"},
        )
        assert second.status_code == 409

    def test_admin_email_collision_rolls_tenant_back(
        self, admin_client: TestClient, db_session: Session, admin_user: User
    ) -> None:
        """If the requested admin email already belongs to an
        existing User, the admin_user step fails (we refuse to
        silently bind a pre-existing user as a new tenant's admin —
        that user may belong to another tenant via existing project
        memberships, and re-binding without consent would be a
        cross-tenant authorization side-channel).

        The tenant flush is rolled back so the slug is freed for a
        clean retry, and the response surfaces both the tenant
        rollback and the admin_user failure for the operator.
        """
        existing_email = admin_user.email
        res = admin_client.post(
            "/api/admin/tenants/onboard",
            json={
                "name": "Onboard-Reuse",
                "slug": "onboard-reuse",
                "admin": {
                    "email": existing_email,
                    "display_name": "Attempted reuse",
                    "password": "supersecret123",
                },
                "project": {"name": "Reuse Study"},
            },
        )
        assert res.status_code == 201
        body = res.json()
        steps = {s["name"]: s for s in body["steps"]}
        assert steps["tenant"]["status"] == "failed"
        assert "rolled back" in steps["tenant"]["detail"].lower()
        assert steps["admin_user"]["status"] == "failed"
        assert "already exists" in steps["admin_user"]["detail"].lower()
        # The project step never runs (the response only carries the
        # tenant + admin_user step entries).
        assert "project" not in steps
        # Slug is free — retry with a different admin email succeeds.
        retry = admin_client.post(
            "/api/admin/tenants/onboard",
            json={
                "name": "Onboard-Reuse",
                "slug": "onboard-reuse",
                "admin": {
                    "email": f"fresh-{uuid.uuid4().hex[:6]}@onboard-reuse.test",
                    "display_name": "Fresh admin",
                    "password": "supersecret123",
                },
                "project": {"name": "Reuse Study"},
            },
        )
        assert retry.status_code == 201, retry.text
        retry_steps = {s["name"]: s for s in retry.json()["steps"]}
        assert retry_steps["tenant"]["status"] == "ok"
        assert retry_steps["admin_user"]["status"] == "ok"
        assert retry_steps["project"]["status"] == "ok"

    def test_non_admin_cannot_call_onboard(self, user_client: TestClient) -> None:
        res = user_client.post(
            "/api/admin/tenants/onboard",
            json={"name": "Forbidden", "slug": "forbidden"},
        )
        assert res.status_code in (401, 403)
