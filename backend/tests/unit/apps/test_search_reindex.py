"""Unit + integration tests for the admin reindex tooling."""

from __future__ import annotations

import uuid
from unittest.mock import MagicMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.search.reindex import reindex_all, reindex_kind

pytestmark = pytest.mark.unit


def _seed_entity(
    db_session: Session,
    project: Project,
    name: str,
    *,
    tenant_id: uuid.UUID | None = None,
) -> uuid.UUID:
    from backend.models.knowledge.entities import Entity

    ent = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        canonical_name=name,
        entity_type="person",
        tenant_id=tenant_id,
    )
    db_session.add(ent)
    db_session.commit()
    db_session.refresh(ent)
    return ent.id


class TestReindexKind:
    def test_walks_every_asset_of_kind(self, db_session: Session, project: Project) -> None:
        _seed_entity(db_session, project, "Alpha")
        _seed_entity(db_session, project, "Beta")
        client = MagicMock()
        result = reindex_kind(db_session, client, AssetKind.ENTITY)
        assert result.kind == "entity"
        assert result.indexed == 2
        assert client.index.call_count == 2

    def test_per_row_failure_counts_not_raises(self, db_session: Session, project: Project) -> None:
        _seed_entity(db_session, project, "Alpha")
        _seed_entity(db_session, project, "Beta")
        client = MagicMock()
        client.index.side_effect = [
            RuntimeError("first bad"),
            None,
        ]
        result = reindex_kind(db_session, client, AssetKind.ENTITY)
        assert result.failed + result.indexed == 2
        assert result.failed >= 1

    def test_empty_kind_returns_zeros(self, db_session: Session) -> None:
        client = MagicMock()
        result = reindex_kind(db_session, client, AssetKind.DATATABLE)
        assert result.indexed == 0
        assert result.failed == 0
        client.index.assert_not_called()


class TestReindexAll:
    def test_iterates_every_kind_when_only_kinds_unset(
        self, db_session: Session, project: Project
    ) -> None:
        _seed_entity(db_session, project, "Alpha")
        client = MagicMock()
        result = reindex_all(db_session, client)
        # One row per kind in the result set.
        assert len(result.per_kind) == len(list(AssetKind))
        # The entity and its project's singleton model studio and Data Map are indexed.
        assert {row.kind for row in result.per_kind if row.indexed} == {
            "entity",
            "model_studio",
            "ontology_studio",
        }
        assert result.total_indexed == 3

    def test_only_kinds_scopes_the_walk(self, db_session: Session, project: Project) -> None:
        _seed_entity(db_session, project, "Alpha")
        client = MagicMock()
        result = reindex_all(db_session, client, only_kinds=(AssetKind.DATATABLE,))
        assert len(result.per_kind) == 1
        assert result.per_kind[0].kind == "datatable"
        assert result.total_indexed == 0

    def test_disabled_client_returns_zero_result(
        self, db_session: Session, project: Project
    ) -> None:
        _seed_entity(db_session, project, "Alpha")
        result = reindex_all(db_session, None)
        # Every kind reported with zeros — nothing pushed.
        assert result.total_indexed == 0
        assert result.total_failed == 0

    def test_tenant_id_scopes_the_walk(self, db_session: Session, project: Project) -> None:
        # Two entities under different tenants — only A's row reindexes.
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        _seed_entity(db_session, project, "Alpha", tenant_id=tenant_a)
        _seed_entity(db_session, project, "Beta", tenant_id=tenant_b)

        client = MagicMock()
        result = reindex_all(db_session, client, only_kinds=(AssetKind.ENTITY,), tenant_id=tenant_a)
        assert result.total_indexed == 1
        assert client.index.call_count == 1

    def test_tenant_id_none_walks_every_row(self, db_session: Session, project: Project) -> None:
        # Pre-tenant-scoping (single-tenant) deployments have NULL on
        # every row; tenant_id=None must reindex them all.
        _seed_entity(db_session, project, "Alpha")
        _seed_entity(db_session, project, "Beta")
        client = MagicMock()
        result = reindex_all(db_session, client, only_kinds=(AssetKind.ENTITY,), tenant_id=None)
        assert result.total_indexed == 2

    def test_tenant_id_includes_null_tenant_rows(
        self, db_session: Session, project: Project
    ) -> None:
        """Tenant-scoping transition state: admin user has a tenant_id stamped
        on their User row, but legacy asset rows still carry
        tenant_id=NULL. The reindex walk must match those NULL-tenant
        rows alongside rows whose tenant matches, otherwise an admin
        clicking "Reindex" silently no-ops on the entire pre-tenant-scoping
        backlog (which is what was happening on production)."""
        admin_tenant = uuid.uuid4()
        other_tenant = uuid.uuid4()
        _seed_entity(db_session, project, "Legacy", tenant_id=None)
        _seed_entity(db_session, project, "OwnedByAdmin", tenant_id=admin_tenant)
        _seed_entity(db_session, project, "OwnedByOther", tenant_id=other_tenant)

        client = MagicMock()
        result = reindex_all(
            db_session,
            client,
            only_kinds=(AssetKind.ENTITY,),
            tenant_id=admin_tenant,
        )
        # Legacy + OwnedByAdmin reindexed; OwnedByOther skipped.
        assert result.total_indexed == 2


class TestReindexEndpointAuth:
    def test_non_admin_blocked(self, user_client: TestClient) -> None:
        resp = user_client.post("/api/admin/search/reindex")
        assert resp.status_code in {401, 403, 404}

    def test_admin_reindex_noop_on_disabled_opensearch(self, admin_client: TestClient) -> None:
        # With OpenSearch disabled, the endpoint returns a fully-
        # populated response with zeroed counts + enabled=false so
        # the admin UI can distinguish "ran but nothing to do"
        # from "OpenSearch unreachable".
        with patch("backend.api.admin.data_assets.search.get_search_client", return_value=None):
            resp = admin_client.post("/api/admin/search/reindex")
        assert resp.status_code == 200
        body = resp.json()
        assert body["enabled"] is False
        assert body["total_indexed"] == 0
        assert len(body["per_kind"]) == len(list(AssetKind))

    def test_admin_reindex_runs_per_kind_subset(self, admin_client: TestClient) -> None:
        fake = MagicMock()
        with patch("backend.api.admin.data_assets.search.get_search_client", return_value=fake):
            resp = admin_client.post("/api/admin/search/reindex", json={"kinds": ["entity"]})
        assert resp.status_code == 200
        body = resp.json()
        assert body["enabled"] is True
        assert len(body["per_kind"]) == 1
        assert body["per_kind"][0]["kind"] == "entity"

    def test_demoted_admin_blocked_at_db_recheck(
        self, admin_client: TestClient, admin_user, db_session: Session
    ) -> None:
        # Pin the stale-JWT defense: an admin demoted in the DB
        # after the JWT was minted must not be able to keep
        # invoking reindex with their old privileges.
        admin_user.is_admin = False
        db_session.add(admin_user)
        db_session.commit()
        with patch("backend.api.admin.data_assets.search.get_search_client", return_value=None):
            resp = admin_client.post("/api/admin/search/reindex")
        assert resp.status_code == 403

    def test_deactivated_admin_blocked_at_db_recheck(
        self, admin_client: TestClient, admin_user, db_session: Session
    ) -> None:
        admin_user.is_active = False
        db_session.add(admin_user)
        db_session.commit()
        with patch("backend.api.admin.data_assets.search.get_search_client", return_value=None):
            resp = admin_client.post("/api/admin/search/reindex")
        assert resp.status_code == 401


class TestTruncation:
    def test_truncated_flag_when_batch_cap_is_reached(
        self, db_session: Session, project: Project
    ) -> None:
        # Seed 3 entities; set batch_cap=2 so the walk stops early
        # and the result reports truncated=True. Operators use
        # this to know to re-invoke the reindex.
        _seed_entity(db_session, project, "A")
        _seed_entity(db_session, project, "B")
        _seed_entity(db_session, project, "C")
        client = MagicMock()
        result = reindex_kind(db_session, client, AssetKind.ENTITY, batch_cap=2)
        assert result.truncated is True
        assert result.indexed == 2

    def test_not_truncated_when_batch_cap_not_reached(
        self, db_session: Session, project: Project
    ) -> None:
        _seed_entity(db_session, project, "A")
        client = MagicMock()
        result = reindex_kind(db_session, client, AssetKind.ENTITY, batch_cap=100)
        assert result.truncated is False


class TestAuditTrail:
    def test_reindex_records_audit_event(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        from sqlmodel import select

        from backend.models.audit.logs import AuditLog

        fake = MagicMock()
        with patch("backend.api.admin.data_assets.search.get_search_client", return_value=fake):
            resp = admin_client.post("/api/admin/search/reindex", json={"kinds": ["entity"]})
        assert resp.status_code == 200
        rows = list(
            db_session.scalars(
                select(AuditLog).where(AuditLog.event_type == "admin.search.reindex")
            )
        )
        assert len(rows) >= 1
        last = rows[-1]
        assert last.details is not None
        assert last.details.get("total_indexed") == 0
        assert last.details.get("requested_kinds") == ["entity"]
