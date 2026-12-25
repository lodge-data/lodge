"""Security review aggregator + admin endpoint tests (M11).

Coverage:
- Aggregator returns zero counts for an empty deployment.
- Each category surfaces correctly when seeded.
- Tenant scoping: tenant-A admin sees only tenant-A rows;
  sysadmin (tenant_id=None) sees all.
- Revoked/deactivated/expired rows are excluded from active
  counts.
- The HTTP endpoint returns the correct shape, gates on admin
  auth, and emits an audit event on every poll.
- Per-row items NEVER carry hashed secrets / encrypted blobs —
  only the operator-visible whitelist.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.models.access.api_keys import ApiKey
from backend.models.access.service_accounts import ServiceAccount
from backend.models.access.users import User
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.models.assets.share_links import AssetShareLink
from backend.models.audit.destinations import AuditDestination
from backend.models.audit.logs import AuditLog
from backend.models.communications.webhook_subscriptions import WebhookSubscription
from backend.models.tenants.tenants import Tenant
from backend.modules.security_review import collect_security_review
from backend.modules.tenants.service import create_tenant

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _wipe(db_session: Session):
    for table in (
        "service_accounts",
        "api_keys",
        "webhook_subscriptions",
        "asset_share_links",
        "asset_embed_tokens",
        "audit_destinations",
    ):
        db_session.execute(text(f"DELETE FROM {table}"))
    db_session.commit()


@pytest.fixture
def two_tenants(db_session: Session) -> tuple[Tenant, Tenant]:
    a = create_tenant(db_session, name="A", slug=f"a-{uuid.uuid4().hex[:6]}")
    b = create_tenant(db_session, name="B", slug=f"b-{uuid.uuid4().hex[:6]}")
    db_session.commit()
    db_session.refresh(a)
    db_session.refresh(b)
    return a, b


def _seed_service_account(
    db_session: Session,
    tenant: Tenant,
    *,
    name: str = "svc",
    deactivated: bool = False,
) -> ServiceAccount:
    """Service accounts require a created_by FK; seed a stub admin
    user per call so the row commits."""
    creator = _seed_admin_user(db_session, tenant)
    sa = ServiceAccount(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        name=name,
        created_by=creator.id,
        deactivated_at=(datetime.now(timezone.utc) if deactivated else None),
    )
    db_session.add(sa)
    db_session.commit()
    return sa


def _seed_api_key(
    db_session: Session,
    tenant: Tenant,
    *,
    name: str = "key",
    revoked: bool = False,
    expired: bool = False,
    user: User | None = None,
) -> ApiKey:
    """ApiKey requires user_id OR service_account_id (xor),
    key_prefix, and created_by. Seed an admin user as both the
    principal AND the issuer for fixture simplicity."""
    creator = user or _seed_admin_user(db_session, tenant)
    now = datetime.now(timezone.utc)
    key = ApiKey(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        user_id=creator.id,
        service_account_id=None,
        name=name,
        key_hash=f"hash-{uuid.uuid4().hex}",
        key_prefix="exk_test",
        created_by=creator.id,
        revoked_at=now if revoked else None,
        expires_at=(now - timedelta(days=1)) if expired else None,
    )
    db_session.add(key)
    db_session.commit()
    return key


def _seed_webhook(
    db_session: Session,
    tenant: Tenant,
    *,
    name: str = "wh",
    enabled: bool = True,
) -> WebhookSubscription:
    """WebhookSubscription requires user_id (FK) and stores the
    Fernet ciphertext in the ``secret`` column (not
    ``signing_secret_encrypted`` — the model name predates the
    convention)."""
    from backend.modules.webhooks.service import encrypt_secret

    user = _seed_admin_user(db_session, tenant)
    wh = WebhookSubscription(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        user_id=user.id,
        name=name,
        url="https://example.com/wh",
        secret=encrypt_secret("x" * 32),
        event_patterns=["asset.archived"],
        enabled=enabled,
    )
    db_session.add(wh)
    db_session.commit()
    return wh


def _seed_share_link(
    db_session: Session,
    tenant: Tenant,
    *,
    revoked: bool = False,
    expired: bool = False,
) -> AssetShareLink:
    now = datetime.now(timezone.utc)
    link = AssetShareLink(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        asset_kind="published_dataset",
        asset_id=uuid.uuid4(),
        token_hash=f"th-{uuid.uuid4().hex}",
        revoked_at=now if revoked else None,
        expires_at=(now - timedelta(hours=1)) if expired else None,
    )
    db_session.add(link)
    db_session.commit()
    return link


def _seed_embed_token(
    db_session: Session,
    tenant: Tenant,
    *,
    revoked: bool = False,
) -> AssetEmbedToken:
    now = datetime.now(timezone.utc)
    tok = AssetEmbedToken(
        id=uuid.uuid4(),
        tenant_id=tenant.id,
        asset_kind="published_dataset",
        asset_id=uuid.uuid4(),
        token_hash=f"et-{uuid.uuid4().hex}",
        revoked_at=now if revoked else None,
    )
    db_session.add(tok)
    db_session.commit()
    return tok


def _seed_audit_destination(
    db_session: Session,
    tenant: Tenant | None,
    *,
    enabled: bool = True,
) -> AuditDestination:
    d = AuditDestination(
        id=uuid.uuid4(),
        tenant_id=tenant.id if tenant else None,
        name=f"d-{uuid.uuid4().hex[:6]}",
        url="https://siem.example.com",
        hmac_secret="x" * 32,
        enabled=enabled,
    )
    db_session.add(d)
    db_session.commit()
    return d


def _seed_admin_user(db_session: Session, tenant: Tenant | None) -> User:
    from backend.core.auth.local import hash_password

    user = User(
        id=uuid.uuid4(),
        email=f"admin-{uuid.uuid4().hex[:6]}@test.local",
        display_name="admin",
        hashed_password=hash_password("x" * 16),
        is_admin=True,
        is_active=True,
        tenant_id=tenant.id if tenant else None,
    )
    db_session.add(user)
    db_session.commit()
    return user


def _client_for(client: TestClient, user: User) -> TestClient:
    pair = tokens.issue_token_pair(user)
    client.headers.pop("X-Tenant-Id", None)
    client.headers.update({"Authorization": f"Bearer {pair.access_token}"})
    return client


# ---------------------------------------------------------------------------
# Aggregator service
# ---------------------------------------------------------------------------


class TestAggregator:
    def test_empty_deployment(self, db_session: Session) -> None:
        report = collect_security_review(db_session, tenant_id=None)
        assert report.total_active == 0
        labels = {c.label for c in report.categories}
        assert labels == {
            "service_accounts",
            "api_keys",
            "webhook_subscriptions",
            "share_links",
            "embed_tokens",
            "audit_destinations",
        }
        for c in report.categories:
            assert c.active_count == 0
            assert c.items == []

    def test_each_category_surfaces(
        self, db_session: Session, two_tenants: tuple[Tenant, Tenant]
    ) -> None:
        a, _b = two_tenants
        _seed_service_account(db_session, a, name="ci-runner")
        _seed_api_key(db_session, a, name="rotation-key")
        _seed_webhook(db_session, a, name="audit-fanout")
        _seed_share_link(db_session, a)
        _seed_embed_token(db_session, a)
        _seed_audit_destination(db_session, a)

        report = collect_security_review(db_session, tenant_id=a.id)
        counts = {c.label: c.active_count for c in report.categories}
        assert counts["service_accounts"] == 1
        assert counts["api_keys"] == 1
        assert counts["webhook_subscriptions"] == 1
        assert counts["share_links"] == 1
        assert counts["embed_tokens"] == 1
        assert counts["audit_destinations"] == 1

    def test_revoked_rows_excluded(
        self, db_session: Session, two_tenants: tuple[Tenant, Tenant]
    ) -> None:
        a, _ = two_tenants
        _seed_service_account(db_session, a, deactivated=True)
        _seed_api_key(db_session, a, revoked=True)
        _seed_api_key(db_session, a, expired=True)
        _seed_webhook(db_session, a, enabled=False)
        _seed_share_link(db_session, a, revoked=True)
        _seed_share_link(db_session, a, expired=True)
        _seed_embed_token(db_session, a, revoked=True)
        _seed_audit_destination(db_session, a, enabled=False)

        report = collect_security_review(db_session, tenant_id=a.id)
        assert report.total_active == 0

    def test_tenant_scoping_excludes_other_tenant(
        self, db_session: Session, two_tenants: tuple[Tenant, Tenant]
    ) -> None:
        a, b = two_tenants
        _seed_service_account(db_session, a, name="for-A")
        _seed_service_account(db_session, b, name="for-B")
        report = collect_security_review(db_session, tenant_id=a.id)
        sa_cat = next(c for c in report.categories if c.label == "service_accounts")
        names = {item["name"] for item in sa_cat.items}
        assert "for-A" in names
        assert "for-B" not in names

    def test_sysadmin_scope_sees_all_tenants(
        self, db_session: Session, two_tenants: tuple[Tenant, Tenant]
    ) -> None:
        a, b = two_tenants
        _seed_service_account(db_session, a, name="for-A")
        _seed_service_account(db_session, b, name="for-B")
        report = collect_security_review(db_session, tenant_id=None)
        sa_cat = next(c for c in report.categories if c.label == "service_accounts")
        names = {item["name"] for item in sa_cat.items}
        assert "for-A" in names
        assert "for-B" in names

    def test_no_secrets_in_items(
        self, db_session: Session, two_tenants: tuple[Tenant, Tenant]
    ) -> None:
        """The privacy invariant: no item dict carries a hashed
        token, key_hash, password_hash, hmac_secret, or encrypted
        ciphertext. Operators view "what exists" not "the credential
        itself."

        Seeds ALL six categories (not just a subset) so the
        forbidden-key check fires against every per-row item
        builder — catches a leak in any category, not just the
        ones the original test happened to seed.
        """
        a, _ = two_tenants
        _seed_service_account(db_session, a, name="leakcheck-svc")
        _seed_api_key(db_session, a, name="leakcheck")
        _seed_webhook(db_session, a, name="leakcheck")
        _seed_share_link(db_session, a)
        _seed_embed_token(db_session, a)
        _seed_audit_destination(db_session, a)
        report = collect_security_review(db_session, tenant_id=a.id)

        forbidden_keys = {
            "key_hash",
            "token_hash",
            "password_hash",
            "hmac_secret",
            "auth_header_value",
            "signing_secret_encrypted",
            # WebhookSubscription's actual ciphertext column is
            # named ``secret`` (not signing_secret_encrypted) —
            # add it explicitly so a future author who copy-pastes
            # the field into the item builder gets caught here.
            "secret",
        }
        for cat in report.categories:
            for item in cat.items:
                for k in forbidden_keys:
                    assert k not in item, f"{cat.label} item leaked {k}"


# ---------------------------------------------------------------------------
# Admin endpoint
# ---------------------------------------------------------------------------


class TestEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/security-review")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/security-review")
        assert res.status_code == 403

    def test_admin_get_returns_rollup(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
    ) -> None:
        a, _ = two_tenants
        admin = _seed_admin_user(db_session, a)
        _seed_service_account(db_session, a, name="visible")
        c = _client_for(client, admin)
        res = c.get("/api/admin/security-review")
        assert res.status_code == 200, res.text
        body = res.json()
        # Tenant scope reflected.
        assert body["tenant_id"] == str(a.id)
        # Service account visible.
        sa_cat = next(cat for cat in body["categories"] if cat["label"] == "service_accounts")
        assert sa_cat["active_count"] == 1
        assert sa_cat["items"][0]["name"] == "visible"

    def test_emits_audit_event(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
    ) -> None:
        from sqlalchemy import func
        from sqlalchemy import select as sa_select

        a, _ = two_tenants
        admin = _seed_admin_user(db_session, a)
        c = _client_for(client, admin)
        before = int(
            db_session.execute(
                sa_select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.event_type == "admin.security.review")
            ).scalar()
            or 0
        )
        c.get("/api/admin/security-review")
        db_session.expire_all()
        after = int(
            db_session.execute(
                sa_select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.event_type == "admin.security.review")
            ).scalar()
            or 0
        )
        assert after == before + 1

    def test_sysadmin_sees_all_tenants_via_endpoint(
        self,
        client: TestClient,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
    ) -> None:
        a, b = two_tenants
        sysadmin = _seed_admin_user(db_session, None)  # tenant_id=None
        _seed_service_account(db_session, a, name="A-svc")
        _seed_service_account(db_session, b, name="B-svc")
        c = _client_for(client, sysadmin)
        res = c.get("/api/admin/security-review")
        assert res.status_code == 200
        body = res.json()
        assert body["tenant_id"] is None
        sa_cat = next(cat for cat in body["categories"] if cat["label"] == "service_accounts")
        names = {item["name"] for item in sa_cat["items"]}
        assert {"A-svc", "B-svc"}.issubset(names)
