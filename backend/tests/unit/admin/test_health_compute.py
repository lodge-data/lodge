"""Tests for compute_asset_health + the scheduled worker handler."""

from __future__ import annotations

import pytest
from sqlalchemy import event
from sqlmodel import Session, select

from backend.models.assets.edges import AssetEdge
from backend.models.assets.health import AssetHealth
from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.descriptor import AssetDescriptor
from backend.modules.health import compute_asset_health
from backend.modules.lineage import record_edge

pytestmark = pytest.mark.unit


def _entity_descriptor(session: Session, project: Project, name: str) -> AssetDescriptor:
    e = Entity(
        project_id=project.id,
        tenant_id=project.tenant_id,
        canonical_name=name,
        entity_type="organization",
    )
    session.add(e)
    session.commit()
    session.refresh(e)
    return AssetDescriptor(
        id=e.id,
        kind=AssetKind.ENTITY,
        name=e.canonical_name,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_at=e.created_at,
        updated_at=e.updated_at,
        archived_at=None,
        last_materialized_at=None,
        staleness=None,
        size_metric=e.mention_count,
        owner_id=None,
        source_ref=None,
        tags=[],
    )


def _document_descriptor(session: Session, project: Project, title: str) -> AssetDescriptor:
    d = Document(
        project_id=project.id,
        tenant_id=project.tenant_id,
        title=title,
        source_path=f"/seed/{title}",
        chunk_count=5,
    )
    session.add(d)
    session.commit()
    session.refresh(d)
    return AssetDescriptor(
        id=d.id,
        kind=AssetKind.DOCUMENT,
        name=d.title,
        project_id=project.id,
        tenant_id=project.tenant_id,
        created_at=d.created_at,
        updated_at=d.updated_at,
        archived_at=None,
        last_materialized_at=None,
        staleness=None,
        size_metric=d.chunk_count,
        owner_id=None,
        source_ref=None,
        tags=[],
    )


class TestComputeAssetHealth:
    def test_counts_edges_without_loading_them(self, db_session: Session, project: Project) -> None:
        """One table can feed a million records; loading them killed the scheduler."""
        source = _document_descriptor(db_session, project, "source")
        for index in range(3):
            target = _entity_descriptor(db_session, project, f"target {index}")
            record_edge(
                db_session,
                upstream_kind=AssetKind.DOCUMENT,
                upstream_id=source.id,
                downstream_kind=AssetKind.ENTITY,
                downstream_id=target.id,
                edge_type="produces",
            )
        db_session.commit()
        tenant_id = project.tenant_id
        loaded: list[object] = []

        def note(edge: AssetEdge, _context: object) -> None:
            loaded.append(edge)

        event.listen(AssetEdge, "load", note)
        db_session.expunge_all()
        try:
            assert compute_asset_health(db_session, source, tenant_id=tenant_id) == 4
        finally:
            event.remove(AssetEdge, "load", note)

        counted = db_session.exec(
            select(AssetHealth).where(
                AssetHealth.asset_id == source.id,
                AssetHealth.metric_name == "downstream_count",
            )
        ).one()
        assert counted.value == {"count": 3}
        assert loaded == []

    def test_writes_four_metrics_for_isolated_asset(
        self, db_session: Session, project: Project
    ) -> None:
        desc = _entity_descriptor(db_session, project, "Alpha Inc")
        written = compute_asset_health(db_session, desc)
        db_session.commit()
        assert written == 4

        rows = {
            r.metric_name: r.value
            for r in db_session.scalars(
                select(AssetHealth).where(AssetHealth.asset_id == desc.id)
            ).all()
        }
        assert set(rows) == {"size", "upstream_count", "downstream_count", "lineage_status"}
        assert rows["upstream_count"] == {"count": 0}
        assert rows["downstream_count"] == {"count": 0}
        assert rows["lineage_status"] == {"status": "isolated"}

    def test_lineage_status_source_when_only_downstream(
        self, db_session: Session, project: Project
    ) -> None:
        """A source asset has outgoing edges but no incoming — lineage
        status should mark it ``source`` so the dashboard can colour
        it distinct from ``intermediate`` nodes."""
        src = _document_descriptor(db_session, project, "source.txt")
        sink_id = _entity_descriptor(db_session, project, "Sink Entity").id
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=src.id,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=sink_id,
            edge_type="produces",
        )
        db_session.commit()

        compute_asset_health(db_session, src)
        db_session.commit()
        status = db_session.scalars(
            select(AssetHealth)
            .where(AssetHealth.asset_id == src.id)
            .where(AssetHealth.metric_name == "lineage_status")
        ).one()
        assert status.value == {"status": "source"}

    def test_intermediate_when_both_sides_exist(
        self, db_session: Session, project: Project
    ) -> None:
        mid = _document_descriptor(db_session, project, "mid.txt")
        up_id = _document_descriptor(db_session, project, "upstream.txt").id
        down_id = _entity_descriptor(db_session, project, "Downstream Entity").id
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=up_id,
            downstream_kind=AssetKind.DOCUMENT,
            downstream_id=mid.id,
            edge_type="derived_from",
        )
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=mid.id,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=down_id,
            edge_type="produces",
        )
        db_session.commit()

        compute_asset_health(db_session, mid)
        db_session.commit()
        status = db_session.scalars(
            select(AssetHealth)
            .where(AssetHealth.asset_id == mid.id)
            .where(AssetHealth.metric_name == "lineage_status")
        ).one()
        assert status.value == {"status": "intermediate"}

    def test_terminal_when_only_upstream(self, db_session: Session, project: Project) -> None:
        sink = _entity_descriptor(db_session, project, "Terminal Entity")
        up_id = _document_descriptor(db_session, project, "terminal-upstream.txt").id
        record_edge(
            db_session,
            upstream_kind=AssetKind.DOCUMENT,
            upstream_id=up_id,
            downstream_kind=AssetKind.ENTITY,
            downstream_id=sink.id,
            edge_type="produces",
        )
        db_session.commit()

        compute_asset_health(db_session, sink)
        db_session.commit()
        status = db_session.scalars(
            select(AssetHealth)
            .where(AssetHealth.asset_id == sink.id)
            .where(AssetHealth.metric_name == "lineage_status")
        ).one()
        assert status.value == {"status": "terminal"}

    def test_size_metric_propagates(self, db_session: Session, project: Project) -> None:
        doc = _document_descriptor(db_session, project, "sized.txt")
        compute_asset_health(db_session, doc)
        db_session.commit()
        size = db_session.scalars(
            select(AssetHealth)
            .where(AssetHealth.asset_id == doc.id)
            .where(AssetHealth.metric_name == "size")
        ).one()
        assert size.value == {"value": 5}

    def test_idempotent_across_runs(self, db_session: Session, project: Project) -> None:
        """Two compute passes on the same asset must collapse to one
        row per metric. Without the upsert the dashboard would see
        duplicates and the table would grow on every tick."""
        desc = _entity_descriptor(db_session, project, "Repeat")
        compute_asset_health(db_session, desc)
        db_session.commit()
        compute_asset_health(db_session, desc)
        db_session.commit()

        count = len(
            list(
                db_session.scalars(select(AssetHealth).where(AssetHealth.asset_id == desc.id)).all()
            )
        )
        assert count == 4

    def test_unknown_kind_returns_zero(self, db_session: Session, project: Project) -> None:
        # Construct a descriptor with a bogus kind (type-cast past
        # the enum). The compute should skip it without writing.
        desc = _entity_descriptor(db_session, project, "OK")
        # Overwrite the kind field to a string that isn't an AssetKind
        # enum value — simulates a legacy row or a schema migration
        # that introduces a kind before the backend deploys.
        desc = desc.model_copy(update={"kind": "some_bogus_kind"})
        written = compute_asset_health(db_session, desc)
        assert written == 0
