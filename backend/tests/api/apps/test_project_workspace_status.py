from __future__ import annotations

from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.models.documents.documents import Document
from backend.models.projects.projects import Project
from backend.models.tables.data_quality_rules import DataQualityRule
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.modules.quality import record_quality_run
from backend.tests.api.apps.project_workspace_test_helpers import seed_workspace_assets

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestWorkspaceLastMaterialized:
    def test_null_when_no_events(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        body = admin_client.get(f"/api/projects/{project.id}/workspace").json()
        for asset in body["assets"]:
            assert asset["last_materialized_at"] is None

    def test_exposes_latest_emitted_at(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        doc = db_session.scalars(
            select(Document).where(Document.project_id == project.id)
        ).first()
        assert doc is not None

        now = datetime.now(timezone.utc)
        older = AssetMaterialization(
            tenant_id=project.tenant_id,
            asset_kind="document",
            asset_id=doc.id,
            emitted_at=now - timedelta(hours=2),
        )
        newer = AssetMaterialization(
            tenant_id=project.tenant_id,
            asset_kind="document",
            asset_id=doc.id,
            emitted_at=now - timedelta(minutes=5),
        )
        db_session.add_all([older, newer])
        db_session.commit()

        body = admin_client.get(f"/api/projects/{project.id}/workspace").json()
        entry = next(a for a in body["assets"] if a["id"] == str(doc.id))
        assert entry["last_materialized_at"] is not None
        # Parsed string will be ISO-8601; compare prefix on year-month-day
        # to avoid timezone-format drift in assertions.
        assert entry["last_materialized_at"].startswith(
            newer.emitted_at.isoformat().rstrip("Z")[:10]
        )

    def test_other_kinds_unaffected(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """Emitting a materialization for an entity must NOT spill onto
        the document row whose UUID happens to collide in tests."""
        seed_workspace_assets(db_session, project)
        doc = db_session.scalars(
            select(Document).where(Document.project_id == project.id)
        ).first()
        assert doc is not None
        # Register the event on the ENTITY kind with the document's id.
        event = AssetMaterialization(
            asset_kind="entity",
            asset_id=doc.id,
        )
        db_session.add(event)
        db_session.commit()

        body = admin_client.get(f"/api/projects/{project.id}/workspace").json()
        entry = next(a for a in body["assets"] if a["id"] == str(doc.id))
        assert entry["last_materialized_at"] is None


class TestWorkspaceStaleness:
    def test_unknown_when_no_materialization(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        body = admin_client.get(f"/api/projects/{project.id}/workspace").json()
        # Every seeded asset has no materialization event → unknown.
        for asset in body["assets"]:
            assert asset["staleness"] == "unknown"

    def test_stale_when_upstream_is_newer(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        doc = db_session.scalars(select(Document).where(Document.project_id == project.id)).first()
        table = db_session.scalars(
            select(DataTable).where(DataTable.project_id == project.id)
        ).first()
        assert doc is not None and table is not None

        now = datetime.now(timezone.utc)
        # Table materialized first, document after → table is stale.
        db_session.add(
            AssetMaterialization(
                tenant_id=project.tenant_id,
                asset_kind="datatable",
                asset_id=table.id,
                emitted_at=now - timedelta(hours=2),
            )
        )
        db_session.add(
            AssetMaterialization(
                tenant_id=project.tenant_id,
                asset_kind="document",
                asset_id=doc.id,
                emitted_at=now,
            )
        )
        db_session.add(
            AssetEdge(
                tenant_id=project.tenant_id,
                upstream_kind="document",
                upstream_id=doc.id,
                downstream_kind="datatable",
                downstream_id=table.id,
                edge_type="produces",
            )
        )
        db_session.commit()

        body = admin_client.get(f"/api/projects/{project.id}/workspace").json()
        table_row = next(a for a in body["assets"] if a["id"] == str(table.id))
        doc_row = next(a for a in body["assets"] if a["id"] == str(doc.id))
        assert table_row["staleness"] == "stale"
        # Document has no upstreams with materialization → fresh.
        assert doc_row["staleness"] == "fresh"

    def test_upstream_pending_names_the_step_that_must_run(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        doc = db_session.scalars(select(Document).where(Document.project_id == project.id)).first()
        table = db_session.scalars(
            select(DataTable).where(DataTable.project_id == project.id)
        ).first()
        transform = db_session.scalars(
            select(Transform).where(Transform.project_id == project.id)
        ).first()
        assert doc is not None and table is not None and transform is not None

        now = datetime.now(timezone.utc)
        # document -> table -> transform. The document changed after the
        # table last read it; the transform ran after the table, so only
        # the table's own step is behind and the transform is waiting on it.
        for kind, asset_id, at in (
            ("document", doc.id, now),
            ("datatable", table.id, now - timedelta(hours=3)),
            ("transform", transform.id, now - timedelta(hours=1)),
        ):
            db_session.add(
                AssetMaterialization(
                    tenant_id=project.tenant_id,
                    asset_kind=kind,
                    asset_id=asset_id,
                    emitted_at=at,
                )
            )
        for up_kind, up_id, down_kind, down_id in (
            ("document", doc.id, "datatable", table.id),
            ("datatable", table.id, "transform", transform.id),
        ):
            db_session.add(
                AssetEdge(
                    tenant_id=project.tenant_id,
                    upstream_kind=up_kind,
                    upstream_id=up_id,
                    downstream_kind=down_kind,
                    downstream_id=down_id,
                    edge_type="produces",
                )
            )
        db_session.commit()

        body = admin_client.get(f"/api/projects/{project.id}/workspace").json()
        rows = {row["id"]: row for row in body["assets"]}
        assert rows[str(table.id)]["staleness"] == "stale"
        assert rows[str(table.id)]["staleness_pending_on"] is None
        assert rows[str(transform.id)]["staleness"] == "upstream_pending"
        assert rows[str(transform.id)]["staleness_pending_on"] == {
            "kind": "datatable",
            "id": str(table.id),
            "name": "survey",
        }

        pin = admin_client.post(
            f"/api/projects/{project.id}/pins",
            json={"asset_kind": "transform", "asset_id": str(transform.id)},
        )
        assert pin.status_code == 201, pin.text
        pinned = admin_client.get(f"/api/projects/{project.id}/pins/descriptors").json()
        assert [row["staleness"] for row in pinned] == ["upstream_pending"]
        assert pinned[0]["staleness_pending_on"]["name"] == "survey"


class TestWorkspaceQualityStatus:
    def test_exposes_and_filters_quality_status(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        seed_workspace_assets(db_session, project)
        doc = db_session.scalars(select(Document).where(Document.project_id == project.id)).first()
        table = db_session.scalars(
            select(DataTable).where(DataTable.project_id == project.id)
        ).first()
        assert doc is not None and table is not None

        rule = DataQualityRule(
            tenant_id=project.tenant_id,
            asset_kind="document",
            asset_id=doc.id,
            name="doc-fails",
            rule_type="not_null",
            enabled=True,
        )
        db_session.add(rule)
        db_session.flush()
        record_quality_run(db_session, rule=rule, outcome="fail")
        db_session.commit()

        body = admin_client.get(f"/api/projects/{project.id}/workspace").json()
        doc_row = next(a for a in body["assets"] if a["id"] == str(doc.id))
        table_row = next(a for a in body["assets"] if a["id"] == str(table.id))
        assert doc_row["quality_status"] == "fail"
        assert table_row["quality_status"] == "no_rules"

        filtered = admin_client.get(
            f"/api/projects/{project.id}/workspace",
            params={"quality_status": "fail"},
        ).json()
        assert {a["id"] for a in filtered["assets"]} == {str(doc.id)}
