"""Tests for the AssetEdge model + lineage service helpers."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session, col, select

from backend.models.access.users import User
from backend.models.assets.edges import AssetEdge
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.modules.assets import AssetKind
from backend.modules.lineage import downstream_of, record_edge, upstream_of
from backend.modules.lineage.bulk import insert_asset_edges_bulk
from backend.tests.support.acting_person import acting_as

pytestmark = pytest.mark.unit


def _project(session: Session, user: User, tenant_id: uuid.UUID) -> Project:
    project = Project(
        id=uuid.uuid4(),
        tenant_id=tenant_id,
        name=f"asset-edge-{uuid.uuid4()}",
        owner_id=user.id,
    )
    session.add(project)
    session.flush()
    return project


def _document(session: Session, project: Project) -> Document:
    document = Document(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        title="Lineage source",
        source_path=f"/tmp/{uuid.uuid4()}.txt",
        mime_type="text/plain",
    )
    session.add(document)
    session.flush()
    return document


def _datatable(session: Session, project: Project) -> DataTable:
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Lineage table",
        pg_table_name=f"asset_edge_{uuid.uuid4().hex}",
    )
    session.add(table)
    session.flush()
    return table


def _entity(session: Session, project: Project) -> Entity:
    entity = Entity(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="record",
        canonical_name="Lineage entity",
    )
    session.add(entity)
    session.flush()
    return entity


def _transform(session: Session, project: Project, user: User) -> Transform:
    transform = Transform(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Lineage transform",
        kind="sql",
        source_code="select 1",
        inputs=[],
        created_by=user.id,
    )
    session.add(transform)
    session.flush()
    return transform


class TestAssetEdgeModel:
    def test_insert_and_readback(
        self, db_session: Session, project: Project, acting_admin: None
    ) -> None:
        edge = AssetEdge(
            upstream_kind=AssetKind.DOCUMENT.value,
            upstream_id=_document(db_session, project).id,
            downstream_kind=AssetKind.DATATABLE.value,
            downstream_id=_datatable(db_session, project).id,
            edge_type="produces",
            edge_metadata={"run_id": "abc"},
        )
        db_session.add(edge)
        db_session.flush()

        fetched = db_session.get(AssetEdge, edge.id)
        assert fetched is not None
        assert fetched.edge_type == "produces"
        assert fetched.edge_metadata == {"run_id": "abc"}
        # The database stamps the organization of the person writing.
        assert fetched.tenant_id == project.tenant_id


class TestRecordEdgeIdempotency:
    def test_copy_bulk_insert_fills_model_defaults(
        self, db_session: Session, admin_user: User
    ) -> None:
        tenant_id = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_id)
        upstream = _datatable(db_session, project)
        downstream = _entity(db_session, project)
        inserted = insert_asset_edges_bulk(
            db_session,
            values=[
                {
                    "tenant_id": tenant_id,
                    "upstream_kind": AssetKind.DATATABLE.value,
                    "upstream_id": upstream.id,
                    "downstream_kind": AssetKind.ENTITY.value,
                    "downstream_id": downstream.id,
                    "edge_type": "produces",
                    "emitter_kind": "system",
                }
            ],
        )
        db_session.flush()

        edge = db_session.exec(
            select(AssetEdge).where(col(AssetEdge.downstream_id) == downstream.id)
        ).one()
        assert inserted == 1
        assert edge.id is not None
        assert edge.created_at is not None
        assert edge.updated_at is not None

    def test_same_tuple_is_physically_idempotent(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        tenant_id = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_id)
        upstream = _document(db_session, project)
        downstream = _datatable(db_session, project)
        kwargs = dict(
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=downstream.id,
            edge_type="produces",
            tenant_id=tenant_id,
        )
        e1 = record_edge(db_session, **kwargs)
        db_session.flush()
        first_state = db_session.execute(
            text("SELECT ctid::text, created_at, updated_at FROM asset_edges WHERE id=:id"),
            {"id": e1.id},
        ).one()
        e2 = record_edge(db_session, **kwargs)
        db_session.flush()

        # Second call returns the same row without a heap update or WAL churn,
        # so the insert-only lineage propagation triggers do not fire again.
        assert e1.id == e2.id
        assert (
            db_session.execute(
                text("SELECT ctid::text, created_at, updated_at FROM asset_edges WHERE id=:id"),
                {"id": e1.id},
            ).one()
            == first_state
        )

    def test_concurrent_same_tuple_returns_the_committed_winner(self, engine: Engine) -> None:
        """A conflict waiter reads the winner in a fresh statement snapshot."""

        tenant_id = uuid.uuid4()
        user_id = uuid.uuid4()
        project_id = uuid.uuid4()
        upstream_id = uuid.uuid4()
        downstream_id = uuid.uuid4()
        with Session(engine) as setup:
            user = User(
                id=user_id,
                email=f"edge-race-{user_id}@test.local",
                display_name="Edge race",
            )
            project = Project(
                id=project_id,
                tenant_id=tenant_id,
                name="Concurrent edge insert",
                owner_id=user_id,
            )
            setup.add(user)
            setup.add(project)
            setup.commit()
        with acting_as(user_id, tenant_id), Session(engine) as setup:
            setup.add(
                Document(
                    id=upstream_id,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    title="Concurrent source",
                    source_path=f"/tmp/{upstream_id}.txt",
                    mime_type="text/plain",
                )
            )
            setup.add(
                DataTable(
                    id=downstream_id,
                    tenant_id=tenant_id,
                    project_id=project_id,
                    display_name="Concurrent target",
                    pg_table_name=f"edge_race_{downstream_id.hex}",
                )
            )
            setup.commit()

        start = Barrier(2)

        def _write() -> uuid.UUID:
            with acting_as(user_id, tenant_id), Session(engine) as writer:
                start.wait()
                edge = record_edge(
                    writer,
                    upstream_kind=AssetKind.DOCUMENT,
                    upstream_id=upstream_id,
                    downstream_kind=AssetKind.DATATABLE,
                    downstream_id=downstream_id,
                    edge_type="produces",
                    tenant_id=tenant_id,
                )
                writer.commit()
                return edge.id

        try:
            with ThreadPoolExecutor(max_workers=2) as executor:
                futures = [executor.submit(_write) for _ in range(2)]
                edge_ids = {future.result() for future in futures}
            assert len(edge_ids) == 1
            with acting_as(user_id, tenant_id), Session(engine) as verifier:
                assert (
                    verifier.scalar(
                        select(AssetEdge).where(
                            col(AssetEdge.upstream_id) == upstream_id,
                            col(AssetEdge.downstream_id) == downstream_id,
                        )
                    )
                    is not None
                )
        finally:
            with engine.begin() as cleanup:
                cleanup.execute(text("DELETE FROM projects WHERE id=:id"), {"id": project_id})
                cleanup.execute(text("DELETE FROM users WHERE id=:id"), {"id": user_id})

    def test_locator_specific_edges_are_distinct(
        self, db_session: Session, admin_user: User
    ) -> None:
        tenant_id = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_id)
        upstream = _document(db_session, project)
        downstream = _datatable(db_session, project)

        first = record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=downstream.id,
            edge_type="produces",
            tenant_id=tenant_id,
            locator={"chunk_index": 0, "start_offset": 0, "end_offset": 12},
            downstream_locator={"cell": {"row_key": "gmail-thread-1", "column": "subject"}},
        )
        second = record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=downstream.id,
            edge_type="produces",
            tenant_id=tenant_id,
            locator={"chunk_index": 0, "start_offset": 13, "end_offset": 28},
            downstream_locator={"cell": {"row_key": "gmail-thread-1", "column": "sender"}},
        )
        duplicate = record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=downstream.id,
            edge_type="produces",
            tenant_id=tenant_id,
            locator={"chunk_index": 0, "start_offset": 13, "end_offset": 28},
            downstream_locator={"cell": {"row_key": "gmail-thread-1", "column": "sender"}},
        )
        db_session.flush()

        assert first.id != second.id
        assert duplicate.id == second.id
        assert second.downstream_locator == {
            "cell": {"row_key": "gmail-thread-1", "column": "sender"}
        }
        assert (
            second.edge_metadata["provenance_envelope"]["output_assets"][0]["locator"]
            == second.downstream_locator
        )

    def test_different_edge_type_creates_separate_row(
        self, db_session: Session, admin_user: User
    ) -> None:
        tenant_id = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_id)
        upstream = _document(db_session, project)
        downstream = _datatable(db_session, project)
        e1 = record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=downstream.id,
            edge_type="produces",
            tenant_id=tenant_id,
        )
        e2 = record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=upstream.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=downstream.id,
            edge_type="cites",
            tenant_id=tenant_id,
        )
        assert e1.id != e2.id

    def test_swapped_direction_is_distinct(self, db_session: Session, admin_user: User) -> None:
        tenant_id = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_id)
        document = _document(db_session, project)
        table = _datatable(db_session, project)
        forward = record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=document.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=table.id,
            edge_type="produces",
            tenant_id=tenant_id,
        )
        reverse = record_edge(
            db_session,
            upstream_kind=AssetKind.DATATABLE,
            upstream_id=table.id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=document.id,
            edge_type="produces",
            tenant_id=tenant_id,
        )
        assert forward.id != reverse.id


class TestTraversal:
    def _seed(
        self,
        db_session: Session,
        admin_user: User,
    ) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
        """Minimal DAG: doc_a -> table_b -> transform_c."""
        tenant_id = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_id)
        document = _document(db_session, project)
        table = _datatable(db_session, project)
        transform = _transform(db_session, project, admin_user)
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=document.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=table.id,
            edge_type="produces",
            tenant_id=tenant_id,
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DATATABLE,
            upstream_id=table.id,
            downstream_kind=AssetKind.TRANSFORM,
            downstream_id=transform.id,
            edge_type="derived_from",
            tenant_id=tenant_id,
        )
        db_session.flush()
        return document.id, table.id, transform.id, tenant_id

    def test_upstream_of_middle(self, db_session: Session, admin_user: User) -> None:
        a, b, _, tenant_id = self._seed(db_session, admin_user)
        edges = upstream_of(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=b,
            tenant_id=tenant_id,
        )
        assert len(edges) == 1
        assert edges[0].upstream_id == a

    def test_downstream_of_middle(self, db_session: Session, admin_user: User) -> None:
        _, b, c, tenant_id = self._seed(db_session, admin_user)
        edges = downstream_of(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=b,
            tenant_id=tenant_id,
        )
        assert len(edges) == 1
        assert edges[0].downstream_id == c

    def test_no_edges_returns_empty(self, db_session: Session) -> None:
        edges = upstream_of(
            db_session,
            asset_kind=AssetKind.ENTITY,
            asset_id=uuid.uuid4(),
        )
        assert edges == []

    def test_traversal_is_one_hop(self, db_session: Session, admin_user: User) -> None:
        """downstream_of(a) returns only b, not c — walking the chain
        is the API layer's job."""
        a, b, _c, tenant_id = self._seed(db_session, admin_user)
        edges = downstream_of(
            db_session,
            asset_kind=AssetKind.DOCUMENT,
            asset_id=a,
            tenant_id=tenant_id,
        )
        assert len(edges) == 1
        assert edges[0].downstream_id == b

    def test_traversal_scopes_to_tenant(self, db_session: Session, admin_user: User) -> None:
        """An edge recorded under tenant A doesn't leak into tenant B's
        traversal, even if the downstream UUID matches."""
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        project = _project(db_session, admin_user, tenant_a)
        document = _document(db_session, project)
        table = _datatable(db_session, project)
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=document.id,
            downstream_kind=AssetKind.DATATABLE,
            downstream_id=table.id,
            edge_type="produces",
            tenant_id=tenant_a,
        )
        db_session.flush()

        a_edges = upstream_of(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=table.id,
            tenant_id=tenant_a,
        )
        b_edges = upstream_of(
            db_session,
            asset_kind=AssetKind.DATATABLE,
            asset_id=table.id,
            tenant_id=tenant_b,
        )
        assert len(a_edges) == 1
        assert b_edges == []
