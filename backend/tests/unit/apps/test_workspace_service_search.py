"""Search fallback tests for the workspace asset service."""

from __future__ import annotations

import pytest
from sqlalchemy import event
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.knowledge.entities import Entity
from backend.modules.assets import AssetKind, count_project_assets, list_project_assets
from backend.tests.unit.apps.workspace_service_test_helpers import _seed_heterogeneous_project

pytestmark = pytest.mark.unit


class TestQSearchFallback:
    """OpenSearch is off in unit tests, so ``q`` exercises the SQL ILIKE
    fallback path. Both name-substring matching and SQL-wildcard escaping
    live there."""

    def test_q_filters_by_substring(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        results = list_project_assets(db_session, project.id, q="interview")

        assert len(results) == 1
        assert results[0].kind is AssetKind.DOCUMENT
        assert results[0].name == "interview-01.txt"

    def test_q_is_case_insensitive(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        upper = list_project_assets(db_session, project.id, q="ALICE")
        lower = list_project_assets(db_session, project.id, q="alice")

        assert {r.id for r in upper} == {r.id for r in lower}
        assert len(upper) == 1
        assert upper[0].kind is AssetKind.ENTITY

    def test_q_wildcard_chars_are_escaped(self, db_session: Session) -> None:
        # ``%`` would otherwise act as an ILIKE wildcard and match
        # everything; the helper escapes it so the user gets a literal
        # search.
        project, _ = _seed_heterogeneous_project(db_session)

        results = list_project_assets(db_session, project.id, q="50%")

        assert results == []

    def test_count_respects_q(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        assert count_project_assets(db_session, project.id, q="alice") == 1
        assert count_project_assets(db_session, project.id, q="nope") == 0

    def test_empty_opensearch_refs_fall_back_to_sql_name_match(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        results = list_project_assets(db_session, project.id, q="interview", q_refs=set())

        assert len(results) == 1
        assert results[0].kind is AssetKind.DOCUMENT
        assert count_project_assets(db_session, project.id, q="interview", q_refs=set()) == 1

    def test_opensearch_refs_are_hybridized_with_sql_name_matches(
        self, db_session: Session
    ) -> None:
        import datetime as dt

        project, ids = _seed_heterogeneous_project(db_session)
        entity_id, document_id, *_ = ids
        entity = db_session.get(Entity, entity_id)
        document = db_session.get(Document, document_id)
        assert entity is not None
        assert document is not None
        now = dt.datetime.now(dt.timezone.utc)
        entity.updated_at = now
        document.updated_at = now - dt.timedelta(days=2)
        db_session.flush()

        stale_index_refs = {(AssetKind.ENTITY.value, entity_id)}
        results = list_project_assets(
            db_session,
            project.id,
            q="interview",
            q_refs=stale_index_refs,
        )

        assert [r.kind for r in results] == [
            AssetKind.DOCUMENT,
            AssetKind.ENTITY,
        ]
        assert (
            count_project_assets(
                db_session,
                project.id,
                q="interview",
                q_refs=stale_index_refs,
            )
            == 2
        )

    def test_blank_q_is_treated_as_no_filter(self, db_session: Session) -> None:
        project, _ = _seed_heterogeneous_project(db_session)

        all_assets = list_project_assets(db_session, project.id)
        with_blank = list_project_assets(db_session, project.id, q="   ")

        assert len(with_blank) == len(all_assets)

    def test_entity_name_lookup_is_shared_by_both_workspace_arms(
        self, db_session: Session
    ) -> None:
        project, ids = _seed_heterogeneous_project(db_session)
        statements: list[str] = []

        def capture(_connection, _cursor, statement, _parameters, _context, _many):
            if "workspace_candidates" in statement:
                statements.append(statement)

        bind = db_session.get_bind()
        event.listen(bind, "before_cursor_execute", capture)
        try:
            rows = list_project_assets(db_session, project.id, q="ALICE", q_refs=set())
        finally:
            event.remove(bind, "before_cursor_execute", capture)
        assert [row.id for row in rows] == [ids[0]]
        assert len(statements) == 1
        assert statements[0].count("lodge_entity_search_candidate_ids(") == 1
        assert "workspace_entity_search_candidates AS MATERIALIZED" in statements[0]
