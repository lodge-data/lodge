"""Tests for the admin asset-health summary endpoint."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.transforms import Transform as _Transform  # noqa: F401
from backend.modules.assets import AssetKind
from backend.modules.health import record_health
from backend.modules.lineage import record_edge

pytestmark = pytest.mark.integration

TEST_TENANT_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")


@pytest.fixture(autouse=True)
def _patch_async_redis(async_redis):
    return async_redis


def _project(
    session: Session,
    owner: User,
    name: str,
    *,
    tenant_id: uuid.UUID | None = None,
) -> Project:
    p = Project(
        id=uuid.uuid4(),
        tenant_id=tenant_id or owner.tenant_id or TEST_TENANT_ID,
        name=name,
        description="x",
        owner_id=owner.id,
    )
    session.add(p)
    session.commit()
    session.refresh(p)
    return p


def _document(
    session: Session,
    project: Project,
    title: str,
    *,
    tenant_id: uuid.UUID | None = None,
) -> Document:
    d = Document(
        tenant_id=tenant_id or project.tenant_id,
        project_id=project.id,
        title=title,
        source_path=f"/seed/{title}",
        chunk_count=0,
    )
    session.add(d)
    session.commit()
    session.refresh(d)
    return d


def _entity(session: Session, project: Project, name: str) -> Entity:
    e = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        canonical_name=name,
        entity_type="organization",
    )
    session.add(e)
    session.commit()
    session.refresh(e)
    return e


def _set_status(session: Session, kind: AssetKind, asset_id: uuid.UUID, status: str) -> None:
    record_health(
        session,
        asset_kind=kind,
        asset_id=asset_id,
        metric_name="lineage_status",
        value={"status": status},
    )


class TestAdminAssetHealth:
    def test_non_admin_is_403(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/asset-health")
        assert res.status_code == 403

    def test_non_admin_exception_assets_is_403(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/asset-health/exceptions")
        assert res.status_code == 403

    def test_groups_by_project_and_kind(
        self,
        admin_client: TestClient,
        admin_user: User,
        db_session: Session,
    ) -> None:
        p = _project(db_session, admin_user, "Health-A")
        d1 = _document(db_session, p, "doc1")
        d2 = _document(db_session, p, "doc2")
        e = _entity(db_session, p, "EntOne")
        _set_status(db_session, AssetKind.DOCUMENT, d1.id, "source")
        _set_status(db_session, AssetKind.DOCUMENT, d2.id, "intermediate")
        _set_status(db_session, AssetKind.ENTITY, e.id, "terminal")
        db_session.commit()

        res = admin_client.get("/api/admin/asset-health")
        assert res.status_code == 200
        body = res.json()
        rows = {
            (r["project_id"], r["kind"]): r for r in body["rows"] if r["project_id"] == str(p.id)
        }
        doc_row = rows[(str(p.id), "document")]
        assert doc_row["total"] == 2
        assert doc_row["empty"] == 2
        assert doc_row["source"] == 1
        assert doc_row["intermediate"] == 1
        assert doc_row["isolated"] == 0
        ent_row = rows[(str(p.id), "entity")]
        assert ent_row["total"] == 1
        assert ent_row["terminal"] == 1

    def test_admin_summary_uses_tenanted_health_rows(
        self,
        admin_client: TestClient,
        admin_user: User,
        db_session: Session,
    ) -> None:
        tenant_id = uuid.uuid4()
        p = _project(db_session, admin_user, "Health-Tenant", tenant_id=tenant_id)
        d = _document(db_session, p, "tenant-doc", tenant_id=tenant_id)
        record_health(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=d.id,
            metric_name="lineage_status",
            value={"status": "source"},
            tenant_id=tenant_id,
        )
        db_session.commit()

        res = admin_client.get("/api/admin/asset-health")
        assert res.status_code == 200
        rows = [
            r
            for r in res.json()["rows"]
            if r["project_id"] == str(p.id) and r["kind"] == "document"
        ]
        assert len(rows) == 1
        assert rows[0]["total"] == 1
        assert rows[0]["source"] == 1
        assert rows[0]["unknown"] == 0

    def test_missing_health_row_counts_as_unknown(
        self,
        admin_client: TestClient,
        admin_user: User,
        db_session: Session,
    ) -> None:
        """Assets without a lineage_status row (worker hasn't run yet)
        must still show up — counted under ``unknown`` so the
        dashboard's total matches the catalog's asset count."""
        p = _project(db_session, admin_user, "Health-Unknown")
        _document(db_session, p, "no-metric-yet")
        db_session.commit()

        res = admin_client.get("/api/admin/asset-health")
        rows = [r for r in res.json()["rows"] if r["project_id"] == str(p.id)]
        assert len(rows) == 1
        row = rows[0]
        assert row["total"] == 1
        assert row["empty"] == 1
        assert row["unknown"] == 1
        assert row["isolated"] == 0

    def test_empty_assets_are_reported_in_asset_health(
        self,
        admin_client: TestClient,
        admin_user: User,
        db_session: Session,
    ) -> None:
        p = _project(db_session, admin_user, "Health-Empty")
        empty = _document(db_session, p, "empty-doc")
        nonempty = _document(db_session, p, "nonempty-doc")
        nonempty.chunk_count = 2
        db_session.add(nonempty)
        _set_status(db_session, AssetKind.DOCUMENT, empty.id, "source")
        _set_status(db_session, AssetKind.DOCUMENT, nonempty.id, "source")
        db_session.commit()

        summary = admin_client.get("/api/admin/asset-health")
        assert summary.status_code == 200
        row = next(
            r
            for r in summary.json()["rows"]
            if r["project_id"] == str(p.id) and r["kind"] == "document"
        )
        assert row["total"] == 2
        assert row["empty"] == 1

        exceptions = admin_client.get("/api/admin/asset-health/exceptions")
        assert exceptions.status_code == 200
        rows = {
            (r["asset_id"], r["status"]): r
            for r in exceptions.json()["rows"]
            if r["project_id"] == str(p.id)
        }
        assert (str(empty.id), "empty") in rows
        assert (str(nonempty.id), "empty") not in rows


    def test_exception_assets_lists_unknown_and_isolated_assets(
        self,
        admin_client: TestClient,
        admin_user: User,
        db_session: Session,
    ) -> None:
        p = _project(db_session, admin_user, "Health-Exceptions")
        unknown = _document(db_session, p, "no-metric-yet")
        isolated = _document(db_session, p, "disconnected")
        source = _document(db_session, p, "healthy-source")
        unknown.chunk_count = 1
        isolated.chunk_count = 1
        source.chunk_count = 1
        db_session.add(unknown)
        db_session.add(isolated)
        db_session.add(source)
        _set_status(db_session, AssetKind.DOCUMENT, isolated.id, "isolated")
        _set_status(db_session, AssetKind.DOCUMENT, source.id, "source")
        db_session.commit()

        res = admin_client.get("/api/admin/asset-health/exceptions")
        assert res.status_code == 200
        rows = {
            (r["asset_id"], r["status"]): r
            for r in res.json()["rows"]
            if r["project_id"] == str(p.id)
        }

        unknown_row = rows[(str(unknown.id), "unknown")]
        assert unknown_row["asset_name"] == "no-metric-yet"
        assert unknown_row["computed_at"] is None
        assert unknown_row["detail_url"] == f"/projects/{p.id}/documents/{unknown.id}"

        isolated_row = rows[(str(isolated.id), "isolated")]
        assert isolated_row["asset_name"] == "disconnected"
        assert isolated_row["computed_at"] is not None
        assert isolated_row["detail_url"] == f"/projects/{p.id}/documents/{isolated.id}"

        assert (str(source.id), "source") not in rows

    def test_archived_assets_excluded(
        self,
        admin_client: TestClient,
        admin_user: User,
        db_session: Session,
    ) -> None:
        from datetime import datetime, timezone

        p = _project(db_session, admin_user, "Health-Arch")
        live = _document(db_session, p, "live")
        archived = _document(db_session, p, "archived")
        archived.archived_at = datetime.now(timezone.utc)
        db_session.add(archived)
        _set_status(db_session, AssetKind.DOCUMENT, live.id, "isolated")
        _set_status(db_session, AssetKind.DOCUMENT, archived.id, "source")
        db_session.commit()

        res = admin_client.get("/api/admin/asset-health")
        rows = [
            r
            for r in res.json()["rows"]
            if r["project_id"] == str(p.id) and r["kind"] == "document"
        ]
        assert len(rows) == 1
        row = rows[0]
        # Only the live doc counts — archived rows are filtered out
        # of the aggregation's asset pass.
        assert row["total"] == 1
        assert row["isolated"] == 1
        assert row["source"] == 0

    def test_integrates_with_record_edge_for_real_status(
        self,
        admin_client: TestClient,
        admin_user: User,
        db_session: Session,
    ) -> None:
        """Wire a real edge graph + a compute pass, confirm the
        dashboard's counts match the actual lineage shape."""
        from backend.modules.assets.descriptor import AssetDescriptor
        from backend.modules.health import compute_asset_health

        p = _project(db_session, admin_user, "Health-Integ")
        src = _document(db_session, p, "source")
        mid = _document(db_session, p, "mid")
        sink = _entity(db_session, p, "sink")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=src.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=mid.id,
            edge_type="derived_from",
            tenant_id=p.tenant_id,
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=mid.id,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=sink.id,
            edge_type="produces",
            tenant_id=p.tenant_id,
        )
        db_session.commit()

        for asset, kind, size in [
            (src, AssetKind.DOCUMENT, 0),
            (mid, AssetKind.DOCUMENT, 0),
            (sink, AssetKind.ENTITY, 0),
        ]:
            compute_asset_health(
                db_session,
                AssetDescriptor(
                    id=asset.id,
                    kind=kind,
                    name="x",
                    project_id=p.id,
                    tenant_id=p.tenant_id,
                    created_at=asset.created_at,
                    updated_at=asset.updated_at,
                    archived_at=None,
                    last_materialized_at=None,
                    staleness=None,
                    size_metric=size,
                    owner_id=None,
                    source_ref=None,
                    tags=[],
                ),
            )
        db_session.commit()

        res = admin_client.get("/api/admin/asset-health")
        rows = {
            (r["project_id"], r["kind"]): r
            for r in res.json()["rows"]
            if r["project_id"] == str(p.id)
        }
        doc_row = rows[(str(p.id), "document")]
        assert doc_row["total"] == 2
        assert doc_row["empty"] == 2
        assert doc_row["source"] == 1
        assert doc_row["intermediate"] == 1
        ent_row = rows[(str(p.id), "entity")]
        assert ent_row["terminal"] == 1
