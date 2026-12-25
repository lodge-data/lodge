"""Cross-tenant data sharing tests."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel

from backend.models.tenants.tenants import Tenant
from backend.modules.tenants.service import create_tenant
from backend.modules.tenants.shares import (
    InvalidShareError,
    can_read_via_share,
    grant_share,
    list_shares_granted_by,
    list_shares_received_by,
    revoke_share,
    revoke_share_for_deleted_asset,
)

pytestmark = pytest.mark.integration


def _two_tenants(session: Session) -> tuple[Tenant, Tenant]:
    a = create_tenant(session, name="Share Owner", slug="share-owner")
    b = create_tenant(session, name="Share Recipient", slug="share-recipient")
    session.commit()
    return a, b


# ---------------------------------------------------------------------------
# Service-level
# ---------------------------------------------------------------------------


class TestGrantShare:
    def test_grant_creates_active_row(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        asset_id = uuid.uuid4()
        summary = grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        assert summary.tenant_owner_id == a.id
        assert summary.tenant_recipient_id == b.id
        assert summary.asset_kind == "datatable"
        assert summary.asset_id == asset_id
        assert summary.revoked_at is None

    def test_idempotent_on_active_grant(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        asset_id = uuid.uuid4()
        first = grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        second = grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        # Same row returned, no duplicate INSERT.
        assert first.id == second.id

    def test_self_share_rejected(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, _ = _two_tenants(db_session)
        with pytest.raises(InvalidShareError):
            grant_share(
                db_session,
                owner_tenant_id=a.id,
                recipient_tenant_id=a.id,
                asset_kind="datatable",
                asset_id=uuid.uuid4(),
            )

    def test_re_grant_after_revoke_reactivates(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # The "revoke + re-grant" path: an admin briefly revokes a
        # share for a compliance review then re-enables it. Should
        # update the SAME row (clearing revoked_at) rather than
        # leaving an active and a revoked row side-by-side.
        a, b = _two_tenants(db_session)
        asset_id = uuid.uuid4()
        first = grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        revoke_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        second = grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        assert first.id == second.id
        assert second.revoked_at is None


class TestRevokeShare:
    def test_revoke_returns_true_on_active(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        asset_id = uuid.uuid4()
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        result = revoke_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        assert result is True

    def test_revoke_idempotent_on_missing(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        result = revoke_share(
            db_session,
            owner_tenant_id=uuid.uuid4(),
            recipient_tenant_id=uuid.uuid4(),
            asset_kind="datatable",
            asset_id=uuid.uuid4(),
        )
        assert result is False

    def test_double_revoke_returns_false(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        asset_id = uuid.uuid4()
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        first = revoke_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        second = revoke_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        assert first is True
        assert second is False


class TestCanReadViaShare:
    def test_grant_then_can_read(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        asset_id = uuid.uuid4()
        assert (
            can_read_via_share(
                db_session,
                recipient_tenant_id=b.id,
                asset_kind="datatable",
                asset_id=asset_id,
            )
            is False
        )
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        assert (
            can_read_via_share(
                db_session,
                recipient_tenant_id=b.id,
                asset_kind="datatable",
                asset_id=asset_id,
            )
            is True
        )

    def test_revoke_blocks_read(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        asset_id = uuid.uuid4()
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        revoke_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        assert (
            can_read_via_share(
                db_session,
                recipient_tenant_id=b.id,
                asset_kind="datatable",
                asset_id=asset_id,
            )
            is False
        )

    def test_third_tenant_cannot_read_via_others_grant(
        self, db_session: Session, redis_client
    ) -> None:  # noqa: ARG002
        # Cross-tenant smuggling: a grant from A to B does NOT
        # confer access on a third tenant C. Pin the per-recipient
        # scoping.
        a, b = _two_tenants(db_session)
        c = create_tenant(db_session, name="Third", slug="share-third")
        db_session.commit()
        asset_id = uuid.uuid4()
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        assert (
            can_read_via_share(
                db_session,
                recipient_tenant_id=c.id,
                asset_kind="datatable",
                asset_id=asset_id,
            )
            is False
        )


class TestListing:
    def test_granted_vs_received(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=uuid.uuid4(),
        )
        db_session.commit()
        granted_a = list_shares_granted_by(db_session, tenant_id=a.id)
        granted_b = list_shares_granted_by(db_session, tenant_id=b.id)
        received_a = list_shares_received_by(db_session, tenant_id=a.id)
        received_b = list_shares_received_by(db_session, tenant_id=b.id)
        assert len(granted_a) == 1
        assert len(granted_b) == 0
        assert len(received_a) == 0
        assert len(received_b) == 1

    def test_revoked_excluded_by_default(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        asset_id = uuid.uuid4()
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        revoke_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        active_only = list_shares_granted_by(db_session, tenant_id=a.id)
        with_revoked = list_shares_granted_by(db_session, tenant_id=a.id, include_revoked=True)
        assert len(active_only) == 0
        assert len(with_revoked) == 1
        assert with_revoked[0].revoked_at is not None


class TestAuditEvents:
    def test_grant_emits_event(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Event row has tenant_id=NULL (cross-tenant action,
        # neither side owns the audit row), and payload carries
        # both tenant ids.
        a, b = _two_tenants(db_session)
        asset_id = uuid.uuid4()
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()

        events_table = SQLModel.metadata.tables["domain_events"]
        stmt = events_table.select().where(events_table.c.verb == "tenant.share.granted")
        rows = db_session.execute(stmt).all()
        matching = [r for r in rows if r._mapping["payload"]["asset_id"] == str(asset_id)]
        assert len(matching) == 1
        event = matching[0]._mapping
        assert event["tenant_id"] is None
        assert event["payload"]["owner_tenant_id"] == str(a.id)
        assert event["payload"]["recipient_tenant_id"] == str(b.id)


# ---------------------------------------------------------------------------
# HTTP endpoints
# ---------------------------------------------------------------------------


class TestEndpoints:
    def _create(self, admin_client: TestClient, slug: str) -> str:
        res = admin_client.post(
            "/api/admin/tenants",
            json={"name": f"S-{slug}", "slug": slug},
        )
        assert res.status_code == 201, res.text
        return res.json()["id"]

    def test_grant_share_201_then_revoke_204(self, admin_client: TestClient, async_redis) -> None:
        a = self._create(admin_client, "share-a")
        b = self._create(admin_client, "share-b")
        asset_id = str(uuid.uuid4())
        grant_url = f"/api/admin/tenants/{a}/shares/{b}/datatable/{asset_id}"
        res = admin_client.post(grant_url)
        # 201 Created — REST contract on POST-creates-resource.
        # The original default 200 was caught by /security.
        assert res.status_code == 201, res.text
        body = res.json()
        assert body["tenant_owner_id"] == a
        assert body["tenant_recipient_id"] == b
        assert body["asset_kind"] == "datatable"
        # Revoke is idempotent → 204 (no presence oracle).
        res = admin_client.delete(grant_url)
        assert res.status_code == 204

    def test_self_share_400(self, admin_client: TestClient, async_redis) -> None:
        a = self._create(admin_client, "self-share")
        asset_id = str(uuid.uuid4())
        res = admin_client.post(f"/api/admin/tenants/{a}/shares/{a}/datatable/{asset_id}")
        assert res.status_code == 400

    def test_grant_unknown_tenant_404(self, admin_client: TestClient, async_redis) -> None:
        bogus = uuid.uuid4()
        a = self._create(admin_client, "real-a")
        asset_id = str(uuid.uuid4())
        res = admin_client.post(f"/api/admin/tenants/{a}/shares/{bogus}/datatable/{asset_id}")
        assert res.status_code == 404

    def test_list_granted_vs_received(self, admin_client: TestClient, async_redis) -> None:
        a = self._create(admin_client, "list-a")
        b = self._create(admin_client, "list-b")
        asset_id = str(uuid.uuid4())
        admin_client.post(f"/api/admin/tenants/{a}/shares/{b}/datatable/{asset_id}")
        granted = admin_client.get(f"/api/admin/tenants/{a}/shares?direction=granted").json()
        received = admin_client.get(f"/api/admin/tenants/{b}/shares?direction=received").json()
        assert len(granted) == 1
        assert len(received) == 1
        assert granted[0]["asset_id"] == asset_id
        assert received[0]["asset_id"] == asset_id

    def test_list_invalid_direction_400(self, admin_client: TestClient, async_redis) -> None:
        a = self._create(admin_client, "dir-a")
        res = admin_client.get(f"/api/admin/tenants/{a}/shares?direction=sideways")
        assert res.status_code == 400

    def test_endpoints_admin_only(
        self,
        user_client: TestClient,
        db_session: Session,
        async_redis,
    ) -> None:
        # Standard pattern: seed via session, hit via user_client.
        a = create_tenant(db_session, name="Perm A", slug="perm-share-a")
        b = create_tenant(db_session, name="Perm B", slug="perm-share-b")
        db_session.commit()
        asset_id = str(uuid.uuid4())
        grant_url = f"/api/admin/tenants/{a.id}/shares/{b.id}/datatable/{asset_id}"
        assert user_client.post(grant_url).status_code in (401, 403)
        assert user_client.delete(grant_url).status_code in (401, 403)
        assert user_client.get(f"/api/admin/tenants/{a.id}/shares").status_code in (401, 403)


class TestAssetDeletion:
    """``revoke_share_for_deleted_asset`` is the lifecycle hook
    asset-delete handlers will call to keep ``can_read_via_share``
    honest. Wiring into per-kind asset deletes is a follow-on; the
    helper itself ships here."""

    def test_revoke_for_deleted_asset_revokes_all_shares(
        self,
        db_session: Session,
        redis_client,
    ) -> None:  # noqa: ARG002
        # Three tenants share the same asset (one owner, two
        # recipients). Asset deletion must revoke ALL three rows
        # so can_read_via_share doesn't keep returning True for
        # the orphan asset_id.
        a = create_tenant(db_session, name="Asset Owner", slug="ad-owner")
        b = create_tenant(db_session, name="R1", slug="ad-r1")
        c = create_tenant(db_session, name="R2", slug="ad-r2")
        db_session.commit()

        asset_id = uuid.uuid4()
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=c.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        # Unrelated share on a DIFFERENT asset to verify the helper
        # doesn't over-revoke.
        unrelated_asset = uuid.uuid4()
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=unrelated_asset,
        )
        db_session.commit()

        revoked_count = revoke_share_for_deleted_asset(
            db_session,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        assert revoked_count == 2

        # can_read_via_share now returns False for the deleted
        # asset on every former recipient.
        assert (
            can_read_via_share(
                db_session,
                recipient_tenant_id=b.id,
                asset_kind="datatable",
                asset_id=asset_id,
            )
            is False
        )
        assert (
            can_read_via_share(
                db_session,
                recipient_tenant_id=c.id,
                asset_kind="datatable",
                asset_id=asset_id,
            )
            is False
        )
        # And the unrelated share on a different asset survives.
        assert (
            can_read_via_share(
                db_session,
                recipient_tenant_id=b.id,
                asset_kind="datatable",
                asset_id=unrelated_asset,
            )
            is True
        )

    def test_revoke_for_deleted_asset_idempotent(
        self,
        db_session: Session,
        redis_client,
    ) -> None:  # noqa: ARG002
        a, b = _two_tenants(db_session)
        asset_id = uuid.uuid4()
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        first = revoke_share_for_deleted_asset(
            db_session,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        db_session.commit()
        # Re-running on the same asset is a no-op (returns 0; no
        # event fires for already-revoked rows).
        second = revoke_share_for_deleted_asset(
            db_session,
            asset_kind="datatable",
            asset_id=asset_id,
        )
        assert first == 1
        assert second == 0

    def test_revoke_for_deleted_asset_kind_scoped(
        self,
        db_session: Session,
        redis_client,
    ) -> None:  # noqa: ARG002
        # An asset_id that happens to match a row of a DIFFERENT
        # kind shouldn't be touched. Pin per-kind isolation.
        a, b = _two_tenants(db_session)
        shared_id = uuid.uuid4()
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=shared_id,
        )
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="document",
            asset_id=shared_id,
        )
        db_session.commit()
        # Delete the datatable side only.
        revoke_share_for_deleted_asset(
            db_session,
            asset_kind="datatable",
            asset_id=shared_id,
        )
        db_session.commit()
        # datatable share gone, document share survives.
        assert (
            can_read_via_share(
                db_session,
                recipient_tenant_id=b.id,
                asset_kind="datatable",
                asset_id=shared_id,
            )
            is False
        )
        assert (
            can_read_via_share(
                db_session,
                recipient_tenant_id=b.id,
                asset_kind="document",
                asset_id=shared_id,
            )
            is True
        )


class TestCascade:
    def test_owner_purge_cascades_share_rows(self, db_session: Session, redis_client) -> None:  # noqa: ARG002
        # Hard-deleting the owner tenant via session.delete (not
        # set_status which is soft-delete) cascades to share rows
        # via the FK.
        a, b = _two_tenants(db_session)
        grant_share(
            db_session,
            owner_tenant_id=a.id,
            recipient_tenant_id=b.id,
            asset_kind="datatable",
            asset_id=uuid.uuid4(),
        )
        db_session.commit()
        assert len(list_shares_received_by(db_session, tenant_id=b.id)) == 1
        db_session.delete(a)
        db_session.commit()
        # Recipient's view of received shares is now empty —
        # CASCADE swept the row.
        assert len(list_shares_received_by(db_session, tenant_id=b.id)) == 0
