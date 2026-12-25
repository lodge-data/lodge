"""Tests for the transform dependency graph."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.projects.projects import Project
from backend.models.transforms import Transform
from backend.modules.transforms.dependency_graph import build_dependency_graph

pytestmark = pytest.mark.integration


def _seed_transform(
    db_session: Session,
    project: Project,
    *,
    display_name: str,
    inputs: list[dict] | None = None,
    output_asset_kind: str | None = None,
    output_asset_id: uuid.UUID | None = None,
    archived: bool = False,
) -> Transform:
    from datetime import datetime, timezone

    t = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=display_name,
        kind="sql",
        source_code="SELECT 1",
        inputs=inputs or [],
        output_asset_kind=output_asset_kind,
        output_asset_id=output_asset_id,
        archived_at=datetime.now(timezone.utc) if archived else None,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


class TestBuildDependencyGraph:
    def test_empty_project_returns_no_nodes(self, db_session: Session, project: Project) -> None:
        graph = build_dependency_graph(db_session, project.id)
        assert graph.nodes == []
        assert graph.edges == []

    def test_chain_emits_directed_edges(self, db_session: Session, project: Project) -> None:
        """T1 produces datatable A; T2 reads A; T3 reads T2's
        output. Graph must show two edges: T1→T2, T2→T3."""
        a_id = uuid.uuid4()
        b_id = uuid.uuid4()
        t1 = _seed_transform(
            db_session,
            project,
            display_name="t1",
            output_asset_kind="datatable",
            output_asset_id=a_id,
        )
        t2 = _seed_transform(
            db_session,
            project,
            display_name="t2",
            inputs=[{"name": "src", "kind": "datatable", "id": str(a_id)}],
            output_asset_kind="datatable",
            output_asset_id=b_id,
        )
        t3 = _seed_transform(
            db_session,
            project,
            display_name="t3",
            inputs=[{"name": "src", "kind": "datatable", "id": str(b_id)}],
        )
        graph = build_dependency_graph(db_session, project.id)
        assert {n.id for n in graph.nodes} == {t1.id, t2.id, t3.id}
        edge_pairs = {(e.from_transform_id, e.to_transform_id) for e in graph.edges}
        assert edge_pairs == {(t1.id, t2.id), (t2.id, t3.id)}

    def test_duplicate_input_slots_dedup_edge(self, db_session: Session, project: Project) -> None:
        """If T2 references T1's output via TWO input slots,
        the edge is still emitted once. The seen_pairs key
        ``(producer, consumer, kind, asset_id)`` uniquely
        identifies the edge so duplicate slots collapse."""
        a_id = uuid.uuid4()
        t1 = _seed_transform(
            db_session,
            project,
            display_name="t1",
            output_asset_kind="datatable",
            output_asset_id=a_id,
        )
        t2 = _seed_transform(
            db_session,
            project,
            display_name="t2",
            # Two slots both pointing at the same upstream
            # asset. (The producer is uniquely T1; the second
            # entry is redundant.)
            inputs=[
                {"name": "src1", "kind": "datatable", "id": str(a_id)},
                {"name": "src2", "kind": "datatable", "id": str(a_id)},
            ],
        )
        graph = build_dependency_graph(db_session, project.id)
        edge_pairs = [(e.from_transform_id, e.to_transform_id) for e in graph.edges]
        assert edge_pairs == [(t1.id, t2.id)]

    def test_input_to_external_asset_emits_no_edge(
        self, db_session: Session, project: Project
    ) -> None:
        """An input pointing at a datatable not produced by
        any transform in this project (e.g. an uploaded file)
        produces NO transform→transform edge."""
        external_id = uuid.uuid4()
        _seed_transform(
            db_session,
            project,
            display_name="t1",
            inputs=[{"name": "src", "kind": "datatable", "id": str(external_id)}],
        )
        graph = build_dependency_graph(db_session, project.id)
        assert graph.edges == []

    def test_placeholder_id_skipped(self, db_session: Session, project: Project) -> None:
        """Templates use a literal sentinel string for
        un-bound input ids. The graph builder skips these
        rather than raising on the bad UUID parse."""
        _seed_transform(
            db_session,
            project,
            display_name="t1",
            inputs=[
                {
                    "name": "src",
                    "kind": "datatable",
                    "id": "<replace-with-datatable-id>",
                }
            ],
        )
        graph = build_dependency_graph(db_session, project.id)
        assert graph.edges == []

    def test_archived_excluded_by_default(self, db_session: Session, project: Project) -> None:
        a_id = uuid.uuid4()
        _seed_transform(
            db_session,
            project,
            display_name="t1",
            output_asset_kind="datatable",
            output_asset_id=a_id,
            archived=True,
        )
        active = _seed_transform(db_session, project, display_name="t2")
        graph = build_dependency_graph(db_session, project.id)
        assert {n.id for n in graph.nodes} == {active.id}

    def test_archived_included_with_flag(self, db_session: Session, project: Project) -> None:
        a_id = uuid.uuid4()
        archived = _seed_transform(
            db_session,
            project,
            display_name="t1",
            output_asset_kind="datatable",
            output_asset_id=a_id,
            archived=True,
        )
        active = _seed_transform(db_session, project, display_name="t2")
        graph = build_dependency_graph(db_session, project.id, include_archived=True)
        assert {n.id for n in graph.nodes} == {archived.id, active.id}

    def test_archived_parent_edge_hidden_until_archived_included(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        output_id = uuid.uuid4()
        archived_parent = _seed_transform(
            db_session,
            project,
            display_name="archived parent",
            output_asset_kind="datatable",
            output_asset_id=output_id,
            archived=True,
        )
        child = _seed_transform(
            db_session,
            project,
            display_name="active child",
            inputs=[{"name": "src", "kind": "datatable", "id": str(output_id)}],
        )

        active_only = build_dependency_graph(db_session, project.id)
        assert {node.id for node in active_only.nodes} == {child.id}
        assert active_only.edges == []

        with_archived = build_dependency_graph(db_session, project.id, include_archived=True)
        assert {node.id for node in with_archived.nodes} == {archived_parent.id, child.id}
        assert [
            (edge.from_transform_id, edge.to_transform_id, edge.via_asset_id)
            for edge in with_archived.edges
        ] == [(archived_parent.id, child.id, output_id)]


class TestEndpoint:
    """Endpoint tests explicitly request ``async_redis`` so the
    auth-path Redis revocation check is patched to fakeredis
    on each test's event loop. Without this, occasional
    "Event loop is closed" RuntimeErrors leak from test-to-
    test across TestClient calls when the real (unreachable)
    Redis client gets bound to a loop that pytest later
    closes."""

    def test_get_dependency_graph_200(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        a_id = uuid.uuid4()
        t1 = _seed_transform(
            db_session,
            project,
            display_name="t1",
            output_asset_kind="datatable",
            output_asset_id=a_id,
        )
        t2 = _seed_transform(
            db_session,
            project,
            display_name="t2",
            inputs=[{"name": "src", "kind": "datatable", "id": str(a_id)}],
        )
        res = admin_client.get(f"/api/projects/{project.id}/transforms/dependency-graph")
        assert res.status_code == 200, res.text
        body = res.json()
        node_ids = {n["id"] for n in body["nodes"]}
        assert node_ids == {str(t1.id), str(t2.id)}
        assert len(body["edges"]) == 1
        assert body["edges"][0]["from_transform_id"] == str(t1.id)
        assert body["edges"][0]["to_transform_id"] == str(t2.id)

    def test_unknown_project_403_or_404(
        self,
        admin_client: TestClient,
        async_redis,
    ) -> None:
        """Anti-enumeration: a well-formed but non-existent
        project id should not 200/empty (would let admin
        enumerate). verify_project_access returns 404."""
        res = admin_client.get(f"/api/projects/{uuid.uuid4()}/transforms/dependency-graph")
        assert res.status_code in (403, 404)

    def test_non_member_cannot_read(
        self,
        admin_client: TestClient,
        async_redis,
        normal_user,
        db_session: Session,
        project: Project,
    ) -> None:
        """Non-member of the project must get 404 (anti-
        enumeration), not 200/empty.

        Restores the original Authorization header before
        returning so a fixture with non-function scope (in
        case pytest's collection sees a class-scoped client)
        can't leak the non-admin token into subsequent tests
        in the same class.
        """
        import backend.core.auth.tokens as tokens

        _seed_transform(db_session, project, display_name="t1")
        original_auth = admin_client.headers.get("Authorization")
        non_admin_token = tokens.issue_token_pair(normal_user).access_token
        admin_client.headers.update({"Authorization": f"Bearer {non_admin_token}"})
        try:
            res = admin_client.get(f"/api/projects/{project.id}/transforms/dependency-graph")
            assert res.status_code in (403, 404)
        finally:
            if original_auth is not None:
                admin_client.headers["Authorization"] = original_auth
            else:
                admin_client.headers.pop("Authorization", None)

    def test_include_archived_query_surfaces_archived_parent_edge(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
    ) -> None:
        output_id = uuid.uuid4()
        parent = _seed_transform(
            db_session,
            project,
            display_name="archived parent api",
            output_asset_kind="datatable",
            output_asset_id=output_id,
            archived=True,
        )
        child = _seed_transform(
            db_session,
            project,
            display_name="active child api",
            inputs=[{"name": "src", "kind": "datatable", "id": str(output_id)}],
        )

        default_res = admin_client.get(f"/api/projects/{project.id}/transforms/dependency-graph")
        assert default_res.status_code == 200, default_res.text
        assert {node["id"] for node in default_res.json()["nodes"]} == {str(child.id)}
        assert default_res.json()["edges"] == []

        archived_res = admin_client.get(
            f"/api/projects/{project.id}/transforms/dependency-graph",
            params={"include_archived": "true"},
        )
        assert archived_res.status_code == 200, archived_res.text
        body = archived_res.json()
        assert {node["id"] for node in body["nodes"]} == {str(parent.id), str(child.id)}
        assert [
            (edge["from_transform_id"], edge["to_transform_id"], edge["via_asset_id"])
            for edge in body["edges"]
        ] == [(str(parent.id), str(child.id), str(output_id))]
