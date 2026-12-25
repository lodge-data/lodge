"""Integration tests for POST /api/search/clicks + CTR aggregation."""

from __future__ import annotations

import uuid

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.search.clicks import SearchClickEvent

pytestmark = pytest.mark.integration


class TestRecordClick:
    def test_happy_path_writes_row(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        asset_id = uuid.uuid4()
        res = admin_client.post(
            "/api/search/clicks",
            json={
                "q": "test query",
                "clicked_kind": "datatable",
                "clicked_id": str(asset_id),
                "clicked_rank": 3,
            },
        )
        assert res.status_code == 204, res.text
        # Confirm the row landed with the expected shape.
        rows = list(
            db_session.scalars(
                select(SearchClickEvent).where(SearchClickEvent.clicked_id == asset_id)
            ).all()
        )
        assert len(rows) == 1
        row = rows[0]
        assert row.q == "test query"
        assert row.clicked_kind == "datatable"
        assert row.clicked_rank == 3

    def test_empty_q_accepted(self, admin_client: TestClient) -> None:
        # Browse-by-facet clicks have an empty q — valid.
        res = admin_client.post(
            "/api/search/clicks",
            json={
                "q": "",
                "clicked_kind": "document",
                "clicked_id": str(uuid.uuid4()),
                "clicked_rank": 1,
            },
        )
        assert res.status_code == 204

    def test_unknown_kind_rejected(self, admin_client: TestClient) -> None:
        res = admin_client.post(
            "/api/search/clicks",
            json={
                "q": "x",
                "clicked_kind": "not_a_real_kind",
                "clicked_id": str(uuid.uuid4()),
                "clicked_rank": 1,
            },
        )
        assert res.status_code == 422

    def test_rank_cap_at_endpoint(self, admin_client: TestClient) -> None:
        # Pydantic schema caps at 10_000; requests above should
        # be rejected at validation (422) before hitting the
        # service layer.
        res = admin_client.post(
            "/api/search/clicks",
            json={
                "q": "x",
                "clicked_kind": "datatable",
                "clicked_id": str(uuid.uuid4()),
                "clicked_rank": 999_999,
            },
        )
        assert res.status_code == 422

    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.post(
            "/api/search/clicks",
            json={
                "q": "x",
                "clicked_kind": "datatable",
                "clicked_id": str(uuid.uuid4()),
                "clicked_rank": 1,
            },
        )
        assert res.status_code in (401, 403)


class TestAnalyticsIncludesClicks:
    def test_summary_surfaces_click_through_rate(
        self,
        admin_client: TestClient,
    ) -> None:
        # Emit a click so the summary has non-zero click stats.
        admin_client.post(
            "/api/search/clicks",
            json={
                "q": "ctr-probe",
                "clicked_kind": "datatable",
                "clicked_id": str(uuid.uuid4()),
                "clicked_rank": 1,
            },
        )
        body = admin_client.get("/api/admin/search/analytics?days=30").json()
        assert "total_clicks" in body
        assert body["total_clicks"] >= 1
        assert "click_through_rate" in body
        # Rate is either a float >= 0 or None (no qualifying
        # queries in-window).
        assert body["click_through_rate"] is None or body["click_through_rate"] >= 0
        assert "top_clicked_queries" in body
        assert isinstance(body["top_clicked_queries"], list)
