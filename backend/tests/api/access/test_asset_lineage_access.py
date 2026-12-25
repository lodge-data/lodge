"""Tests for asset lineage access."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.core.middleware.principal_context import AccessPrincipal
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tenants.tenants import Tenant
from backend.modules.assets import AssetKind
from backend.modules.lineage import record_edge
from backend.modules.permissions import add_member
from backend.tests.api.apps.asset_lineage_helpers import (
    seed_document,
    seed_historical_edge,
    seed_project,
)
from backend.tests.support.guest_access import define_dimension, grant_principal, restrict_record

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


class TestLineageEndpointAccess:
    def test_graph_read_is_scoped_to_origin_tenant(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        tenant_a = Tenant(name="Tenant A", slug="tenant-a", status="active")
        tenant_b = Tenant(name="Tenant B", slug="tenant-b", status="active")
        db_session.add(tenant_a)
        db_session.add(tenant_b)
        db_session.commit()
        db_session.refresh(tenant_a)
        db_session.refresh(tenant_b)

        project.tenant_id = tenant_a.id
        db_session.add(project)
        db_session.commit()
        db_session.refresh(project)

        visible = seed_document(db_session, project, "tenant-visible.txt")
        origin = seed_document(db_session, project, "tenant-origin.txt")
        hidden_same_ids = uuid.uuid4()
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=visible.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=origin.id,
            edge_type="derived_from",
            tenant_id=tenant_a.id,
        )
        seed_historical_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=hidden_same_ids,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=origin.id,
            edge_type="derived_from",
            tenant_id=tenant_b.id,
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{origin.id}/lineage",
            params={"direction": "upstream", "depth": 2},
        )
        assert res.status_code == 200, res.text
        body = res.json()
        node_ids = {node["id"] for node in body["nodes"]}
        edge_upstream_ids = {edge["upstream_id"] for edge in body["edges"]}
        assert node_ids == {str(origin.id), str(visible.id)}
        assert edge_upstream_ids == {str(visible.id)}

    def test_node_carries_project_id_and_accessible_flag(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """Within a single project, every node reports the same
        project_id and ``accessible=true`` so the frontend has the
        signal to render cross-project UI later."""
        a = seed_document(db_session, project, "pid_a.txt")
        b = seed_document(db_session, project, "pid_b.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="derived_from",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{b.id}/lineage",
            params={"direction": "upstream", "depth": 5},
        )
        assert res.status_code == 200
        body = res.json()
        for node in body["nodes"]:
            assert node["project_id"] == str(project.id)
            assert node["accessible"] is True

    def test_node_carries_display_name(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """The lineage response populates ``name`` from the asset's
        per-kind ``name_column`` (``title`` for documents) so the
        frontend can render readable graphs instead of short UUIDs."""
        upstream_doc = seed_document(db_session, project, "Upstream Title")
        origin_doc = seed_document(db_session, project, "Origin Title")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream_doc.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=origin_doc.id,
            edge_type="derived_from",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{origin_doc.id}/lineage",
            params={"direction": "upstream", "depth": 1},
        )
        assert res.status_code == 200
        body = res.json()
        names_by_id = {n["id"]: n["name"] for n in body["nodes"]}
        assert names_by_id[str(upstream_doc.id)] == "Upstream Title"
        assert names_by_id[str(origin_doc.id)] == "Origin Title"
        assert body["origin"]["name"] == "Origin Title"

    def test_cycle_is_bounded(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """A cycle in the edge graph must not explode the traversal."""
        a = seed_document(db_session, project, "cyc_a.txt")
        b = seed_document(db_session, project, "cyc_b.txt")
        # a → b → a (deliberate cycle). Different edge_type so the
        # unique constraint doesn't dedupe them.
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=a.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=b.id,
            edge_type="derived_from",
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=b.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=a.id,
            edge_type="produces",
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{a.id}/lineage",
            params={"direction": "downstream", "depth": 10},
        )
        assert res.status_code == 200
        body = res.json()
        ids = {n["id"] for n in body["nodes"]}
        # Both nodes appear, bounded.
        assert ids == {str(a.id), str(b.id)}

    def test_restricted_same_project_neighbor_is_absent_until_the_viewer_is_entitled(
        self,
        user_client: TestClient,
        normal_user: User,
        project: Project,
        db_session: Session,
    ) -> None:
        add_member(
            db_session,
            project_id=project.id,
            user_id=normal_user.id,
            role="viewer",
        )
        source = seed_document(db_session, project, "restricted_source.txt")
        source_id = source.id
        derived = seed_document(db_session, project, "open_derived.txt")
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=source.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=derived.id,
            edge_type="derived_from",
        )
        defined = define_dimension(db_session, project, "team", ["staff"])
        restrict_record(db_session, defined, "documents", source.id, "staff")
        db_session.commit()
        path = f"/api/assets/document/{derived.id}/lineage"
        params = {"direction": "upstream", "depth": 1}

        hidden = user_client.get(path, params=params)
        assert hidden.status_code == 200, hidden.text
        assert {node["id"] for node in hidden.json()["nodes"]} == {str(derived.id)}
        assert hidden.json()["edges"] == []

        grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "staff")
        db_session.commit()
        shown = user_client.get(path, params=params)
        assert shown.status_code == 200, shown.text
        assert {node["id"] for node in shown.json()["nodes"]} == {str(derived.id), str(source_id)}
        assert [edge["upstream_id"] for edge in shown.json()["edges"]] == [str(source_id)]
        assert "policy_taint" not in shown.json()["edges"][0]


class TestCrossProjectLineage:
    """Edges that span project boundaries are walked, but details of
    neighboring projects are only exposed when the caller has access.
    """

    def test_admin_sees_neighbor_in_other_project_as_accessible(
        self,
        admin_client: TestClient,
        admin_user: User,
        project: Project,
        db_session: Session,
    ) -> None:
        other = seed_project(db_session, admin_user, "admin-second")
        other.tenant_id = project.tenant_id
        db_session.add(other)
        db_session.commit()
        db_session.refresh(other)
        origin = seed_document(db_session, project, "x_origin.txt")
        upstream = seed_document(db_session, other, "x_upstream.txt")
        seed_historical_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=origin.id,
            edge_type="derived_from",
            tenant_id=project.tenant_id,
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{origin.id}/lineage",
            params={"direction": "upstream", "depth": 2},
        )
        assert res.status_code == 200
        body = res.json()
        nodes = {n["id"]: n for n in body["nodes"]}
        assert nodes[str(upstream.id)]["project_id"] == str(other.id)
        # Admin has visibility into both projects.
        assert nodes[str(upstream.id)]["accessible"] is True
        # Edge itself is returned unconditionally.
        assert len(body["edges"]) == 1

    def test_non_owner_does_not_see_the_neighbor_or_the_edge(
        self,
        user_client: TestClient,
        admin_user: User,
        normal_user: User,
        db_session: Session,
    ) -> None:
        """The caller owns one project (the origin) but a neighbor
        lives in a project owned by somebody else. An edge is visible
        only when both of its ends are, so neither comes back."""
        tenant = Tenant(name="Lineage Tenant A", slug="lineage-tenant-a", status="active")
        db_session.add(tenant)
        db_session.commit()
        db_session.refresh(tenant)
        mine = seed_project(db_session, normal_user, "mine")
        theirs = seed_project(db_session, admin_user, "theirs")
        mine.tenant_id = tenant.id
        theirs.tenant_id = tenant.id
        db_session.add(mine)
        db_session.add(theirs)
        db_session.commit()
        origin = seed_document(db_session, mine, "c_origin.txt")
        neighbor = seed_document(db_session, theirs, "c_neighbor.txt")
        seed_historical_edge(
            db_session,
            tenant_id=tenant.id,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=neighbor.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=origin.id,
            edge_type="derived_from",
            locator={"paragraph_id": 4},
            downstream_locator={"paragraph_id": 9},
        )
        db_session.commit()

        res = user_client.get(
            f"/api/assets/document/{origin.id}/lineage",
            params={"direction": "upstream", "depth": 2},
        )
        assert res.status_code == 200
        body = res.json()
        nodes = {n["id"]: n for n in body["nodes"]}
        assert nodes[str(origin.id)]["accessible"] is True
        assert nodes[str(origin.id)]["project_id"] == str(mine.id)
        assert set(nodes) == {str(origin.id)}
        assert body["edges"] == []
        assert str(neighbor.id) not in res.text and str(theirs.id) not in res.text

    def test_owner_of_both_sees_both_accessible(
        self,
        user_client: TestClient,
        normal_user: User,
        db_session: Session,
    ) -> None:
        tenant = Tenant(name="Lineage Tenant B", slug="lineage-tenant-b", status="active")
        db_session.add(tenant)
        db_session.commit()
        db_session.refresh(tenant)
        a_proj = seed_project(db_session, normal_user, "a-owned")
        b_proj = seed_project(db_session, normal_user, "b-owned")
        a_proj.tenant_id = tenant.id
        b_proj.tenant_id = tenant.id
        db_session.add(a_proj)
        db_session.add(b_proj)
        db_session.commit()
        origin = seed_document(db_session, a_proj, "both_origin.txt")
        upstream = seed_document(db_session, b_proj, "both_upstream.txt")
        seed_historical_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=origin.id,
            edge_type="derived_from",
            tenant_id=tenant.id,
        )
        db_session.commit()

        res = user_client.get(
            f"/api/assets/document/{origin.id}/lineage",
            params={"direction": "upstream", "depth": 2},
        )
        body = res.json()
        nodes = {n["id"]: n for n in body["nodes"]}
        assert nodes[str(origin.id)]["accessible"] is True
        assert nodes[str(upstream.id)]["accessible"] is True

    def test_neighbor_ownership_does_not_grant_origin_graph_read(
        self,
        user_client: TestClient,
        admin_user: User,
        normal_user: User,
        db_session: Session,
    ) -> None:
        tenant = Tenant(name="Lineage Tenant C", slug="lineage-tenant-c", status="active")
        db_session.add(tenant)
        db_session.commit()
        db_session.refresh(tenant)
        mine = seed_project(db_session, normal_user, "permission-mine")
        theirs = seed_project(db_session, admin_user, "permission-theirs")
        mine.tenant_id = tenant.id
        theirs.tenant_id = tenant.id
        db_session.add(mine)
        db_session.add(theirs)
        db_session.commit()
        owned_neighbor = seed_document(db_session, mine, "permission_neighbor.txt")
        protected_origin = seed_document(db_session, theirs, "permission_origin.txt")
        seed_historical_edge(
            db_session,
            tenant_id=tenant.id,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=owned_neighbor.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=protected_origin.id,
            edge_type="derived_from",
        )
        db_session.commit()

        res = user_client.get(
            f"/api/assets/document/{protected_origin.id}/lineage",
            params={"direction": "upstream", "depth": 2},
        )

        assert res.status_code == 404

    def test_missing_asset_ref_is_filtered_from_response(
        self,
        admin_client: TestClient,
        project: Project,
        db_session: Session,
    ) -> None:
        """An edge can reference an asset id that no longer exists
        (hard-delete happened after the edge was recorded). Dangling
        refs are omitted from the user-facing graph so the response
        never contains ownerless lineage nodes."""
        origin = seed_document(db_session, project, "m_origin.txt")
        ghost_id = uuid.uuid4()
        seed_historical_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=ghost_id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=origin.id,
            edge_type="derived_from",
            tenant_id=project.tenant_id,
        )
        db_session.commit()

        res = admin_client.get(
            f"/api/assets/document/{origin.id}/lineage",
            params={"direction": "upstream", "depth": 2},
        )
        body = res.json()
        nodes = {n["id"]: n for n in body["nodes"]}
        assert str(origin.id) in nodes
        assert str(ghost_id) not in nodes
        assert body["edges"] == []
