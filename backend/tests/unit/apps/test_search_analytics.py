"""Search analytics — log + summarize + admin endpoint."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

from backend.models.access.users import User
from backend.models.search.queries import SearchQuery
from backend.modules.search.analytics import log_query, summarize

pytestmark = pytest.mark.unit


def _seed_query(
    session: Session,
    *,
    user_id: uuid.UUID,
    q: str,
    results: int,
    when: datetime,
) -> None:
    row = SearchQuery(
        user_id=user_id,
        q=q,
        filter_count=0,
        results_count=results,
        emitted_at=when,
    )
    session.add(row)
    session.commit()


class TestLogQuery:
    def test_happy_path_persists(self, db_session: Session, normal_user: User) -> None:
        log_query(
            db_session,
            user_id=normal_user.id,
            q="alpha",
            filter_count=2,
            results_count=17,
            latency_ms=42,
        )
        db_session.commit()
        from sqlmodel import select as sm_select

        rows = list(db_session.scalars(sm_select(SearchQuery)).all())
        assert len(rows) == 1

    def test_truncates_overlong_q(self, db_session: Session, normal_user: User) -> None:
        long_q = "a" * 5000
        log_query(
            db_session,
            user_id=normal_user.id,
            q=long_q,
            filter_count=0,
            results_count=0,
        )
        db_session.commit()
        from sqlmodel import select as sm_select

        row = db_session.scalars(sm_select(SearchQuery)).first()
        assert row is not None
        # 512 column cap via max_length + defensive slice in log_query.
        assert len(row.q) == 512

    def test_negative_counts_clamped(self, db_session: Session, normal_user: User) -> None:
        # Defensive — no real caller sends negatives, but the clamp
        # prevents bad data from reaching aggregation queries.
        log_query(
            db_session,
            user_id=normal_user.id,
            q="ok",
            filter_count=-5,
            results_count=-10,
        )
        db_session.commit()
        from sqlmodel import select as sm_select

        row = db_session.scalars(sm_select(SearchQuery)).first()
        assert row is not None
        assert row.filter_count == 0
        assert row.results_count == 0


class TestSummarize:
    def test_totals_match_window(self, db_session: Session, normal_user: User) -> None:
        now = datetime.now(timezone.utc)
        _seed_query(db_session, user_id=normal_user.id, q="alpha", results=5, when=now)
        _seed_query(db_session, user_id=normal_user.id, q="alpha", results=5, when=now)
        _seed_query(db_session, user_id=normal_user.id, q="beta", results=0, when=now)
        summary = summarize(db_session)
        assert summary.total_queries == 3
        assert summary.zero_result_queries == 1
        assert summary.unique_users == 1

    def test_top_queries_sorted_by_count(self, db_session: Session, normal_user: User) -> None:
        now = datetime.now(timezone.utc)
        for _ in range(3):
            _seed_query(db_session, user_id=normal_user.id, q="alpha", results=5, when=now)
        _seed_query(db_session, user_id=normal_user.id, q="beta", results=5, when=now)
        summary = summarize(db_session)
        assert len(summary.top_queries) == 2
        assert summary.top_queries[0].q == "alpha"
        assert summary.top_queries[0].count == 3
        assert summary.top_queries[1].q == "beta"

    def test_empty_q_excluded_from_top_lists(self, db_session: Session, normal_user: User) -> None:
        # Browse-only (empty q) queries would dominate; excluded.
        now = datetime.now(timezone.utc)
        for _ in range(5):
            _seed_query(db_session, user_id=normal_user.id, q="", results=5, when=now)
        _seed_query(db_session, user_id=normal_user.id, q="real", results=5, when=now)
        summary = summarize(db_session)
        assert len(summary.top_queries) == 1
        assert summary.top_queries[0].q == "real"

    def test_since_window_excludes_old_rows(self, db_session: Session, normal_user: User) -> None:
        now = datetime.now(timezone.utc)
        old = now - timedelta(days=45)
        _seed_query(db_session, user_id=normal_user.id, q="old", results=0, when=old)
        _seed_query(db_session, user_id=normal_user.id, q="new", results=0, when=now)
        summary = summarize(db_session, since=now - timedelta(days=30))
        assert summary.total_queries == 1
        assert summary.top_zero_result_queries[0].q == "new"


class TestAnalyticsEndpoint:
    def test_non_admin_blocked(self, user_client: TestClient) -> None:
        resp = user_client.get("/api/admin/search/analytics")
        assert resp.status_code in {401, 403, 404}

    def test_admin_happy_path(
        self, admin_client: TestClient, db_session: Session, admin_user: User
    ) -> None:
        now = datetime.now(timezone.utc)
        _seed_query(db_session, user_id=admin_user.id, q="alpha", results=5, when=now)
        _seed_query(db_session, user_id=admin_user.id, q="beta", results=0, when=now)
        resp = admin_client.get("/api/admin/search/analytics?days=7&top_n=5")
        assert resp.status_code == 200
        body = resp.json()
        assert body["total_queries"] == 2
        assert body["zero_result_queries"] == 1
        assert any(q["q"] == "alpha" for q in body["top_queries"])
        assert any(q["q"] == "beta" for q in body["top_zero_result_queries"])

    def test_endpoint_logs_search_query(
        self, admin_client: TestClient, db_session: Session
    ) -> None:
        resp = admin_client.get("/api/search/assets?q=verify-log")
        assert resp.status_code == 200
        from sqlmodel import select as sm_select

        rows = list(db_session.scalars(sm_select(SearchQuery)))
        assert any(r.q == "verify-log" for r in rows)

    def test_commit_failure_does_not_surface_to_caller(self, admin_client: TestClient) -> None:
        # Simulate a DB-level constraint failure at commit (e.g.
        # FK miss if the user row was deleted between parse_actor
        # and commit). The primary search result MUST still
        # return 200 — analytics writes never mask the response.
        from sqlalchemy.exc import IntegrityError

        def _raising_commit(*args, **kwargs):
            raise IntegrityError("simulated FK miss", None, None)

        with patch("backend.api.assets.search.get_session") as patched_get_session:
            # Bind the patched commit to the same session context
            # manager the endpoint uses.
            import contextlib

            from backend.api.deps import get_session as real_get_session

            @contextlib.contextmanager
            def _wrap():
                with real_get_session() as s:
                    s.commit = _raising_commit  # type: ignore[method-assign]
                    yield s

            patched_get_session.side_effect = _wrap
            resp = admin_client.get("/api/search/assets?q=commit-fail")
        assert resp.status_code == 200
