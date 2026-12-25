"""Incident-response export-bundle tests (M12).

Coverage:
- Aggregator slices audit_log by time window correctly.
- Tenant scoping (admin sees own + sysadmin sees all).
- Asset lineage walk includes versions + publications, capped.
- Config snapshot carries only bool/presence-flags — no secrets.
- HTTP endpoint validates window, refuses >90d, rejects partial
  asset-scope, emits its own audit event.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

import backend.core.auth.tokens as tokens
from backend.core.ops.audit_log import record_event
from backend.models.access.users import User
from backend.models.assets.versions import AssetVersion
from backend.models.audit.logs import AuditLog
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.models.tenants.tenants import Tenant
from backend.modules.incident_response import build_incident_bundle
from backend.modules.tenants.service import create_tenant
from backend.tests.support.acting_person import acting_as
from backend.tests.support.audit_chain_tampering import audit_chain_tampering

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _wipe(db_session: Session):
    with audit_chain_tampering(db_session):
        for table in (
            "audit_log",
            "asset_versions",
            "published_datasets",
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


def _seed_audit_event(
    db_session: Session,
    *,
    event_type: str,
    actor: User | None = None,
) -> AuditLog:
    from sqlalchemy import select as sa_select

    record_event(
        session=db_session,
        event_type=event_type,
        actor_email=actor.email if actor else "fixture@test.local",
        target_type="incident-test",
        target_id="t",
        details={"note": event_type},
    )
    return db_session.execute(
        sa_select(AuditLog)
        .where(AuditLog.event_type == event_type)
        .order_by(AuditLog.created_at.desc())  # type: ignore[attr-defined]
        .limit(1)
    ).scalar_one()


# ---------------------------------------------------------------------------
# Aggregator
# ---------------------------------------------------------------------------


class TestAggregator:
    def test_empty_window(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        bundle = build_incident_bundle(
            db_session,
            started_at=now - timedelta(hours=1),
            ended_at=now,
            tenant_id=None,
        )
        assert bundle.audit_entries == []
        assert bundle.audit_truncated is False
        assert bundle.config is not None
        assert bundle.asset_lineage == []

    def test_audit_window_includes_in_range_excludes_out(self, db_session: Session) -> None:
        # Seed two events: one in-window, one before.
        _seed_audit_event(db_session, event_type="m12.test.in_window")
        # Reset created_at on a second event to be way before.
        old = _seed_audit_event(db_session, event_type="m12.test.before")
        with audit_chain_tampering(db_session):
            db_session.execute(
                text(
                    "UPDATE audit_log SET created_at = '2020-01-01T00:00:00+00:00' WHERE id = :id"
                ),
                {"id": str(old.id)},
            )
            db_session.commit()

        now = datetime.now(timezone.utc)
        bundle = build_incident_bundle(
            db_session,
            started_at=now - timedelta(hours=1),
            ended_at=now + timedelta(minutes=1),
            tenant_id=None,
        )
        types = [e.event_type for e in bundle.audit_entries]
        assert "m12.test.in_window" in types
        assert "m12.test.before" not in types

    def test_started_at_after_ended_at_raises(self, db_session: Session) -> None:
        now = datetime.now(timezone.utc)
        with pytest.raises(ValueError, match="started_at"):
            build_incident_bundle(
                db_session,
                started_at=now,
                ended_at=now - timedelta(hours=1),
                tenant_id=None,
            )

    def test_tenant_scoping_excludes_other(
        self, db_session: Session, two_tenants: tuple[Tenant, Tenant]
    ) -> None:
        a, b = two_tenants
        admin_a = _seed_admin_user(db_session, a)
        admin_b = _seed_admin_user(db_session, b)
        # Two events, one per tenant. record_event derives tenant_id
        # from the actor's contextvar — to seed cleanly we manually
        # patch the tenant_id post-insert.
        ev_a = _seed_audit_event(db_session, event_type="m12.scope.a", actor=admin_a)
        ev_b = _seed_audit_event(db_session, event_type="m12.scope.b", actor=admin_b)
        with audit_chain_tampering(db_session):
            db_session.execute(
                text("UPDATE audit_log SET tenant_id = :t WHERE id = :id"),
                {"t": str(a.id), "id": str(ev_a.id)},
            )
            db_session.execute(
                text("UPDATE audit_log SET tenant_id = :t WHERE id = :id"),
                {"t": str(b.id), "id": str(ev_b.id)},
            )
            db_session.commit()

        now = datetime.now(timezone.utc)
        bundle = build_incident_bundle(
            db_session,
            started_at=now - timedelta(hours=1),
            ended_at=now + timedelta(minutes=1),
            tenant_id=a.id,
        )
        types = [e.event_type for e in bundle.audit_entries]
        assert "m12.scope.a" in types
        assert "m12.scope.b" not in types

    def test_asset_lineage_includes_versions_and_publications(
        self,
        db_session: Session,
        two_tenants: tuple[Tenant, Tenant],
    ) -> None:
        a, _ = two_tenants
        owner = _seed_admin_user(db_session, a)
        asset_id = uuid.uuid4()
        project = Project(
            id=uuid.uuid4(),
            tenant_id=a.id,
            name="incident-proj",
            owner_id=owner.id,
        )
        db_session.add(project)
        db_session.commit()
        with acting_as(owner, a.id):
            db_session.add(
                Document(
                    id=asset_id,
                    tenant_id=a.id,
                    project_id=project.id,
                    title="incident-doc",
                    source_path="incident.pdf",
                )
            )
            db_session.commit()
        # Seed two AssetVersion rows + one PublishedDataset.
        for n in (1, 2):
            v = AssetVersion(
                id=uuid.uuid4(),
                tenant_id=a.id,
                asset_kind="document",
                asset_id=asset_id,
                version_number=n,
                snapshot={"v": n},
                label=f"v{n}",
            )
            db_session.add(v)
        db_session.commit()

        pub = PublishedDataset(
            id=uuid.uuid4(),
            tenant_id=a.id,
            project_id=project.id,
            source_type="document",
            source_id=asset_id,
            source_name_at_publish="incident-doc",
            published_by=owner.id,
            visibility="org",
            label="published-incident",
        )
        db_session.add(pub)
        db_session.commit()

        now = datetime.now(timezone.utc)
        bundle = build_incident_bundle(
            db_session,
            started_at=now - timedelta(hours=1),
            ended_at=now + timedelta(minutes=1),
            tenant_id=a.id,
            asset_kind="document",
            asset_id=asset_id,
        )
        kinds = [e.kind for e in bundle.asset_lineage]
        assert kinds.count("version") == 2
        assert kinds.count("publication") == 1

    def test_null_tenant_audit_excluded_from_tenant_scope(
        self, db_session: Session, two_tenants: tuple[Tenant, Tenant]
    ) -> None:
        """/security M12: NULL-tenant audit_log rows are
        system-level events, not "legacy rows visible to all".
        A tenant admin's bundle MUST exclude them — otherwise
        another tenant's pre-backfill audit details would leak."""
        a, _ = two_tenants
        # Seed two events: one for tenant A, one with NULL tenant_id.
        ev_a = _seed_audit_event(db_session, event_type="m12.null.tenant_a")
        ev_null = _seed_audit_event(db_session, event_type="m12.null.system_level")
        with audit_chain_tampering(db_session):
            db_session.execute(
                text("UPDATE audit_log SET tenant_id = :t WHERE id = :id"),
                {"t": str(a.id), "id": str(ev_a.id)},
            )
            db_session.execute(
                text("UPDATE audit_log SET tenant_id = NULL WHERE id = :id"),
                {"id": str(ev_null.id)},
            )
            db_session.commit()

        now = datetime.now(timezone.utc)
        bundle = build_incident_bundle(
            db_session,
            started_at=now - timedelta(hours=1),
            ended_at=now + timedelta(minutes=1),
            tenant_id=a.id,
        )
        types = [e.event_type for e in bundle.audit_entries]
        assert "m12.null.tenant_a" in types
        assert "m12.null.system_level" not in types

    def test_config_snapshot_fields_are_bool_or_iso_only(self) -> None:
        """/security M12: ConfigSnapshot must surface bool /
        presence-flag fields ONLY. A future contributor adding a
        free-form string (e.g. an OIDC provider URL or a tenant
        name) would silently leak the value into every bundle.
        Enforce the invariant via type-hint introspection."""
        import typing

        from backend.modules.incident_response.service import (
            ConfigSnapshot,
        )

        # ``from __future__ import annotations`` stores annotations
        # as strings; ``get_type_hints`` resolves them to real
        # types so the comparison is on the runtime class.
        hints = typing.get_type_hints(ConfigSnapshot)
        for name, hint in hints.items():
            if name == "collected_at":
                # ISO-format timestamp string — explicitly allowed.
                continue
            assert hint is bool, (
                f"ConfigSnapshot.{name}: expected bool, got "
                f"{hint!r}. Add a bool projection in "
                "_config_snapshot() or update this guard if a new "
                "non-secret field type is genuinely required."
            )

    def test_config_carries_no_secrets(self, db_session: Session) -> None:
        """Privacy invariant: bundle.config has bool / presence-
        flag fields only — never raw key material or connection
        strings."""
        import json

        now = datetime.now(timezone.utc)
        bundle = build_incident_bundle(
            db_session,
            started_at=now - timedelta(hours=1),
            ended_at=now,
            tenant_id=None,
        )
        assert bundle.config is not None
        # to_dict()'s config section must contain no key-shaped
        # strings — every value is a bool or a short ISO date.
        cfg_json = json.dumps(bundle.config.__dict__)
        assert "LODGE_SECRET_KEY" not in cfg_json
        assert "client_secret" not in cfg_json.lower()
        # Specific booleans are present.
        assert "object_storage_encryption_set" in bundle.config.__dict__
        assert "tenant_export_encryption_set" in bundle.config.__dict__


# ---------------------------------------------------------------------------
# Endpoint
# ---------------------------------------------------------------------------


class TestEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.post(
            "/api/admin/incident-bundles",
            json={
                "started_at": "2026-01-01T00:00:00+00:00",
                "ended_at": "2026-01-02T00:00:00+00:00",
            },
        )
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.post(
            "/api/admin/incident-bundles",
            json={
                "started_at": "2026-01-01T00:00:00+00:00",
                "ended_at": "2026-01-02T00:00:00+00:00",
            },
        )
        assert res.status_code == 403

    def test_window_too_wide_rejected(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/incident-bundles",
            json={
                "started_at": "2024-01-01T00:00:00+00:00",
                "ended_at": "2026-01-01T00:00:00+00:00",
            },
        )
        assert res.status_code == 400, res.text
        assert "window" in res.text.lower()

    def test_inverted_window_rejected(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/incident-bundles",
            json={
                "started_at": "2026-02-01T00:00:00+00:00",
                "ended_at": "2026-01-01T00:00:00+00:00",
            },
        )
        assert res.status_code == 400

    def test_partial_asset_scope_rejected(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/admin/incident-bundles",
            json={
                "started_at": "2026-04-01T00:00:00+00:00",
                "ended_at": "2026-04-02T00:00:00+00:00",
                "asset_kind": "document",
            },
        )
        assert res.status_code == 400

    def test_returns_bundle(self, admin_client: TestClient, db_session: Session) -> None:
        _seed_audit_event(db_session, event_type="m12.endpoint.test")
        now = datetime.now(timezone.utc)
        res = admin_client.post(
            "/api/admin/incident-bundles",
            json={
                "started_at": (now - timedelta(hours=1)).isoformat(),
                "ended_at": (now + timedelta(minutes=1)).isoformat(),
            },
        )
        assert res.status_code == 201, res.text
        body = res.json()
        assert "audit_entries" in body
        assert "config" in body
        assert "asset_lineage" in body
        types = [e["event_type"] for e in body["audit_entries"]]
        assert "m12.endpoint.test" in types

    def test_emits_audit_event(self, admin_client: TestClient, db_session: Session) -> None:
        from sqlalchemy import func
        from sqlalchemy import select as sa_select

        before = int(
            db_session.execute(
                sa_select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.event_type == "admin.incident.bundle_exported")
            ).scalar()
            or 0
        )
        now = datetime.now(timezone.utc)
        admin_client.post(
            "/api/admin/incident-bundles",
            json={
                "started_at": (now - timedelta(hours=1)).isoformat(),
                "ended_at": now.isoformat(),
            },
        )
        db_session.expire_all()
        after = int(
            db_session.execute(
                sa_select(func.count())
                .select_from(AuditLog)
                .where(AuditLog.event_type == "admin.incident.bundle_exported")
            ).scalar()
            or 0
        )
        assert after == before + 1
