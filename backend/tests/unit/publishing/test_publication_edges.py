"""Tests for publication → asset_edge emission + backfill."""

from __future__ import annotations

import uuid
from typing import Any, Optional

import pytest
from sqlmodel import Session, select

import backend.core.publishing.base as publishing_base
from backend.core.auth.base import AuthUser
from backend.core.publishing.backfill import backfill_publication_edges
from backend.core.publishing.base import PublishAdapter, register_adapter
from backend.core.publishing.service import publish, source_kind_for
from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.modules.assets import AssetKind

pytestmark = pytest.mark.unit


class _StubAdapter(PublishAdapter):
    """Minimal adapter that doesn't touch any real source storage."""

    source_type = "document_workspace"
    schema_version = 1

    def build_snapshot(
        self,
        session: Session,
        source_id: uuid.UUID,
        *,
        project_id: Optional[uuid.UUID] = None,
        source_version_id: Optional[uuid.UUID] = None,
        actor: Optional[AuthUser] = None,
    ) -> tuple[dict[str, Any], str]:
        return ({"stub": True}, f"stub-{source_id.hex[:6]}")


@pytest.fixture(autouse=True)
def _register_stub():
    # ``_registry`` is a module-level dict; swapping it with a stub for
    # this file's tests would leak into downstream test files that
    # expect the real document_workspace adapter. Snapshot + restore.
    original = publishing_base._registry.get("document_workspace")
    register_adapter(_StubAdapter())
    yield
    if original is None:
        publishing_base._registry.pop("document_workspace", None)
    else:
        publishing_base._registry["document_workspace"] = original


def _seed_workspace(session: Session, project: Project) -> DocumentWorkspace:
    ws = DocumentWorkspace(
        project_id=project.id,
        tenant_id=project.tenant_id,
        name="stub",
        description=None,
    )
    session.add(ws)
    session.flush()
    return ws


class TestPublishEmitsEdge:
    def test_source_to_publication_edge_created(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        project.tenant_id = uuid.uuid4()
        db_session.add(project)
        db_session.flush()
        ws = _seed_workspace(db_session, project)
        pub = publish(
            db_session,
            project_id=project.id,
            source_type="document_workspace",
            source_id=ws.id,
            user_id=admin_user.id,
            visibility="org",
            label="pub-v1",
        )
        db_session.flush()

        edge = db_session.scalars(
            select(AssetEdge)
            .where(AssetEdge.upstream_kind == AssetKind.DOCUMENT_WORKSPACE.value)
            .where(AssetEdge.upstream_id == ws.id)
            .where(AssetEdge.downstream_id == pub.id)
        ).one_or_none()
        assert edge is not None
        assert edge.edge_type == "publishes"
        assert pub.tenant_id == project.tenant_id
        assert edge.tenant_id == project.tenant_id
        assert edge.edge_metadata is not None
        assert edge.edge_metadata["publication_label"] == "pub-v1"
        assert edge.created_by == admin_user.id

    def test_parent_publication_emits_derived_from(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        project.tenant_id = uuid.uuid4()
        db_session.add(project)
        db_session.flush()
        ws = _seed_workspace(db_session, project)
        parent = publish(
            db_session,
            project_id=project.id,
            source_type="document_workspace",
            source_id=ws.id,
            user_id=admin_user.id,
            visibility="org",
            label="parent",
        )
        child = publish(
            db_session,
            project_id=project.id,
            source_type="document_workspace",
            source_id=ws.id,
            user_id=admin_user.id,
            visibility="org",
            label="child",
            parent_publication_id=parent.id,
        )
        db_session.flush()

        derived = db_session.scalars(
            select(AssetEdge)
            .where(AssetEdge.upstream_kind == AssetKind.PUBLISHED_DATASET.value)
            .where(AssetEdge.upstream_id == parent.id)
            .where(AssetEdge.downstream_id == child.id)
            .where(AssetEdge.edge_type == "derived_from")
        ).one_or_none()
        assert derived is not None
        assert derived.tenant_id == project.tenant_id

    def test_republish_same_source_is_idempotent(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        """Each publication is a new row, so the first publishes-edge
        is (source → pub1). A second publication from the same source
        creates a new (source → pub2) edge — distinct downstream_id
        means distinct row, NOT a duplicate."""
        ws = _seed_workspace(db_session, project)
        p1 = publish(
            db_session,
            project_id=project.id,
            source_type="document_workspace",
            source_id=ws.id,
            user_id=admin_user.id,
            visibility="org",
            label="p1",
        )
        p2 = publish(
            db_session,
            project_id=project.id,
            source_type="document_workspace",
            source_id=ws.id,
            user_id=admin_user.id,
            visibility="org",
            label="p2",
        )
        db_session.flush()
        edges = list(
            db_session.scalars(
                select(AssetEdge)
                .where(AssetEdge.upstream_id == ws.id)
                .where(AssetEdge.edge_type == "publishes")
            ).all()
        )
        downstream_ids = {e.downstream_id for e in edges}
        assert downstream_ids == {p1.id, p2.id}


class TestSourceKindMap:
    @pytest.mark.parametrize(
        "source_type, expected",
        [
            ("document_workspace", AssetKind.DOCUMENT_WORKSPACE),
            ("transform", AssetKind.TRANSFORM),
        ],
    )
    def test_known_types(self, source_type: str, expected: AssetKind) -> None:
        assert source_kind_for(source_type) is expected

    def test_network_returns_none_because_polymorphic(self) -> None:
        # ``"network"`` publications can back either a NetworkMapping
        # (legacy) or a NetworkWorkspace (current). The static map
        # can't answer either way — resolve_source_kind owns the
        # dispatch.
        assert source_kind_for("network") is None

    def test_unknown_type_returns_none(self) -> None:
        assert source_kind_for("no-such-type") is None


class TestBackfill:
    def test_adds_edge_for_existing_row_without_one(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        project.tenant_id = uuid.uuid4()
        db_session.add(project)
        db_session.flush()
        # Insert a PublishedDataset directly, skipping the publish()
        # path so no edge gets emitted — simulating a row that
        # predates edge emission.
        source_id = _seed_workspace(db_session, project).id
        pub = PublishedDataset(
            project_id=project.id,
            source_type="document_workspace",
            source_id=source_id,
            source_name_at_publish="legacy",
            published_by=admin_user.id,
            visibility="org",
            label="legacy-pub",
            payload={},
        )
        db_session.add(pub)
        db_session.commit()

        counts = backfill_publication_edges(db_session)
        db_session.commit()

        assert counts["source_edges"] == 1
        edge = db_session.scalars(
            select(AssetEdge)
            .where(AssetEdge.upstream_id == source_id)
            .where(AssetEdge.downstream_id == pub.id)
        ).one()
        assert edge.edge_type == "publishes"
        assert edge.tenant_id == project.tenant_id

    def test_idempotent_on_rerun(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        project.tenant_id = uuid.uuid4()
        db_session.add(project)
        db_session.flush()
        source_id = _seed_workspace(db_session, project).id
        pub = PublishedDataset(
            project_id=project.id,
            source_type="document_workspace",
            source_id=source_id,
            source_name_at_publish="legacy",
            published_by=admin_user.id,
            visibility="org",
            label="legacy-pub",
            payload={},
        )
        db_session.add(pub)
        db_session.commit()

        backfill_publication_edges(db_session)
        db_session.commit()
        backfill_publication_edges(db_session)
        db_session.commit()

        edges = list(
            db_session.scalars(select(AssetEdge).where(AssetEdge.upstream_id == source_id)).all()
        )
        assert len(edges) == 1

    def test_skips_unknown_source_type(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        project.tenant_id = uuid.uuid4()
        db_session.add(project)
        db_session.flush()
        pub = PublishedDataset(
            project_id=project.id,
            source_type="future-source-kind",
            source_id=uuid.uuid4(),
            source_name_at_publish="x",
            published_by=admin_user.id,
            visibility="org",
            label="x",
            payload={},
        )
        db_session.add(pub)
        db_session.commit()

        counts = backfill_publication_edges(db_session)
        assert counts["skipped"] == 1
        assert counts["source_edges"] == 0

    def test_skips_tenantless_rows_instead_of_emitting_invisible_edges(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        project.tenant_id = None
        db_session.add(project)
        db_session.flush()
        source_id = uuid.uuid4()
        pub = PublishedDataset(
            project_id=project.id,
            tenant_id=None,
            source_type="document_workspace",
            source_id=source_id,
            source_name_at_publish="legacy",
            published_by=admin_user.id,
            visibility="org",
            label="legacy-pub",
            payload={},
        )
        db_session.add(pub)
        db_session.commit()

        counts = backfill_publication_edges(db_session)

        assert counts["skipped"] == 1
        assert counts["source_edges"] == 0
        emitted_edges = list(
            db_session.scalars(select(AssetEdge).where(AssetEdge.upstream_id == source_id))
        )
        assert emitted_edges == []
