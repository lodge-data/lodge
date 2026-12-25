"""Tests for the OpenSearch document builder + CDC indexer."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import MagicMock

import pytest
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.events.domain_events import DomainEvent
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.search import (
    build_document,
    dispatch_recent_events,
    index_asset,
    index_name_for,
)
from backend.modules.search.indexer import _distinct_asset_keys

pytestmark = pytest.mark.unit


def _make_datatable(
    db_session: Session,
    project: Project,
    *,
    display_name: str = "sales",
    archived_at: datetime | None = None,
) -> uuid.UUID:
    from backend.models.tables.data_tables import DataTable

    table = DataTable(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=display_name,
        pg_table_name=f"t_{uuid.uuid4().hex[:8]}",
        columns=[],
        row_count=0,
        archived_at=archived_at,
    )
    db_session.add(table)
    db_session.commit()
    db_session.refresh(table)
    return table.id


def _make_entity(db_session: Session, project: Project) -> uuid.UUID:
    from backend.models.knowledge.entities import Entity

    entity = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        canonical_name="Alice Example",
        entity_type="person",
    )
    db_session.add(entity)
    db_session.commit()
    db_session.refresh(entity)
    return entity.id


class TestBuildDocument:
    def test_missing_asset_returns_none(self, db_session: Session) -> None:
        doc = build_document(db_session, AssetKind.DATATABLE, uuid.uuid4())
        assert doc is None

    def test_happy_path_datatable(self, db_session: Session, project: Project) -> None:
        tid = _make_datatable(db_session, project, display_name="orders")
        doc = build_document(db_session, AssetKind.DATATABLE, tid)
        assert doc is not None
        assert doc["id"] == str(tid)
        assert doc["kind"] == AssetKind.DATATABLE.value
        assert doc["name"] == "orders"
        assert doc["project_id"] == str(project.id)
        assert doc["archived_at"] is None
        assert doc["tags"] == []
        assert doc["glossary_terms"] == []
        assert doc["quality_status"] == "no_rules"

    def test_archived_at_included(self, db_session: Session, project: Project) -> None:
        archived_at = datetime.now(timezone.utc)
        tid = _make_datatable(db_session, project, archived_at=archived_at)
        doc = build_document(db_session, AssetKind.DATATABLE, tid)
        assert doc is not None
        assert doc["archived_at"] == archived_at.isoformat()

    def test_entity_name_from_canonical_name_column(
        self, db_session: Session, project: Project
    ) -> None:
        eid = _make_entity(db_session, project)
        doc = build_document(db_session, AssetKind.ENTITY, eid)
        assert doc is not None
        assert doc["name"] == "Alice Example"

    def test_tags_included(self, db_session: Session, project: Project, acting_admin: None) -> None:
        from backend.models.assets.tags import AssetTag

        tid = _make_datatable(db_session, project)
        db_session.add(
            AssetTag(
                id=uuid.uuid4(),
                project_id=project.id,
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=tid,
                label="finance",
            )
        )
        db_session.add(
            AssetTag(
                id=uuid.uuid4(),
                project_id=project.id,
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=tid,
                label="quarterly",
            )
        )
        db_session.commit()
        doc = build_document(db_session, AssetKind.DATATABLE, tid)
        assert doc is not None
        assert doc["tags"] == ["finance", "quarterly"]


class TestIndexAsset:
    def test_indexes_existing_asset(self, db_session: Session, project: Project) -> None:
        client = MagicMock()
        tid = _make_datatable(db_session, project)
        result = index_asset(client, db_session, AssetKind.DATATABLE, tid)
        assert result == "indexed"
        client.index.assert_called_once()
        kwargs = client.index.call_args.kwargs
        assert kwargs["index"] == index_name_for(AssetKind.DATATABLE)
        assert kwargs["id"] == f"main:{tid}"
        assert kwargs["body"]["id"] == str(tid)

    def test_deletes_when_asset_missing(self, db_session: Session) -> None:
        client = MagicMock()
        ghost = uuid.uuid4()
        result = index_asset(client, db_session, AssetKind.DATATABLE, ghost)
        assert result == "deleted"
        client.delete.assert_called_once()
        client.index.assert_not_called()

    def test_index_error_reports_failed(self, db_session: Session, project: Project) -> None:
        client = MagicMock()
        client.index.side_effect = RuntimeError("mapping rejected")
        tid = _make_datatable(db_session, project)
        result = index_asset(client, db_session, AssetKind.DATATABLE, tid)
        assert result == "failed"


class TestDistinctAssetKeys:
    def test_dedups_repeated_writes(self) -> None:
        asset = uuid.uuid4()
        events = [
            DomainEvent(verb="asset.tag.added", asset_kind="datatable", asset_id=asset),
            DomainEvent(verb="asset.tag.removed", asset_kind="datatable", asset_id=asset),
            DomainEvent(verb="asset.tag.added", asset_kind="datatable", asset_id=asset),
        ]
        keys = _distinct_asset_keys(events)
        assert keys == [(AssetKind.DATATABLE, asset)]

    def test_skips_events_without_asset_scope(self) -> None:
        events = [
            DomainEvent(verb="project.created", project_id=uuid.uuid4()),
            DomainEvent(verb="project.member.added"),
        ]
        assert _distinct_asset_keys(events) == []

    def test_skips_unknown_kinds(self) -> None:
        events = [DomainEvent(verb="x.y", asset_kind="deprecated_kind", asset_id=uuid.uuid4())]
        assert _distinct_asset_keys(events) == []


class TestDispatchRecentEvents:
    def test_noop_on_disabled_client(self, db_session: Session) -> None:
        # client=None simulates opensearch_enabled=false.
        result = dispatch_recent_events(db_session, None)
        assert result.indexed == 0
        assert result.failed == 0

    def test_indexes_each_distinct_touched_asset(
        self, db_session: Session, project: Project, admin_user: User
    ) -> None:
        client = MagicMock()
        tid = _make_datatable(db_session, project)
        # Emit two events against the same asset — should collapse to
        # one index write.
        now = datetime.now(timezone.utc)
        for verb in ("asset.tag.added", "asset.tag.removed"):
            ev = DomainEvent(
                verb=verb,
                asset_kind=AssetKind.DATATABLE.value,
                asset_id=tid,
                actor_id=admin_user.id,
                project_id=project.id,
                payload={},
                emitted_at=now,
            )
            db_session.add(ev)
        db_session.commit()
        result = dispatch_recent_events(db_session, client)
        assert result.indexed == 1
        assert client.index.call_count == 1

    def test_lookback_excludes_old_events(self, db_session: Session, project: Project) -> None:
        client = MagicMock()
        tid = _make_datatable(db_session, project)
        now = datetime.now(timezone.utc)
        old_ev = DomainEvent(
            verb="asset.tag.added",
            asset_kind=AssetKind.DATATABLE.value,
            asset_id=tid,
            project_id=project.id,
            payload={},
            emitted_at=now - timedelta(hours=2),
        )
        db_session.add(old_ev)
        db_session.commit()
        result = dispatch_recent_events(db_session, client, lookback=timedelta(minutes=5), now=now)
        assert result.indexed == 0
        client.index.assert_not_called()
