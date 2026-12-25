"""Integration tests for the SLO surface dashboards."""

from __future__ import annotations

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.models.documents.documents import Document
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.models.projects.projects import Project
from backend.modules.slo.dashboards import (
    STATUS_BREACHED,
    STATUS_DEGRADED,
    STATUS_OK,
    STATUS_UNKNOWN,
    compute_surface_dashboards,
)

pytestmark = pytest.mark.integration


def _wipe(db_session: Session, table: str) -> None:
    db_session.execute(text(f"DELETE FROM {table}"))
    db_session.commit()


class TestIngestionSurface:
    def test_no_terminal_documents_unknown(self, db_session: Session) -> None:
        _wipe(db_session, "documents")
        surfaces = compute_surface_dashboards(db_session)
        s = next(s for s in surfaces if s.surface == "ingestion")
        assert s.status == STATUS_UNKNOWN

    def test_perfect_success_ok(self, db_session: Session, project: Project) -> None:
        _wipe(db_session, "documents")
        for i in range(20):
            db_session.add(
                Document(
                    title=f"doc-{i}",
                    source_path="local://",
                    mime_type="text/plain",
                    project_id=project.id,
                    processing_status="success",
                )
            )
        db_session.commit()
        surfaces = compute_surface_dashboards(db_session)
        s = next(s for s in surfaces if s.surface == "ingestion")
        assert s.status == STATUS_OK
        assert "20/20" in s.measured

    def test_below_degraded_floor_breached(self, db_session: Session, project: Project) -> None:
        _wipe(db_session, "documents")
        # 90% success rate is below the 95% degraded floor →
        # breached. (10 success, 1 failed → 90.9%.)
        for i in range(10):
            db_session.add(
                Document(
                    title=f"ok-{i}",
                    source_path="local://",
                    mime_type="text/plain",
                    project_id=project.id,
                    processing_status="success",
                )
            )
        db_session.add(
            Document(
                title="bad",
                source_path="local://",
                mime_type="text/plain",
                project_id=project.id,
                processing_status="failed",
            )
        )
        db_session.commit()
        surfaces = compute_surface_dashboards(db_session)
        s = next(s for s in surfaces if s.surface == "ingestion")
        assert s.status == STATUS_BREACHED

    def test_in_degraded_band(self, db_session: Session, project: Project) -> None:
        _wipe(db_session, "documents")
        # 97% success → between 95% degraded and 99% ok floors.
        for i in range(97):
            db_session.add(
                Document(
                    title=f"ok-{i}",
                    source_path="local://",
                    mime_type="text/plain",
                    project_id=project.id,
                    processing_status="success",
                )
            )
        for i in range(3):
            db_session.add(
                Document(
                    title=f"bad-{i}",
                    source_path="local://",
                    mime_type="text/plain",
                    project_id=project.id,
                    processing_status="failed",
                )
            )
        db_session.commit()
        surfaces = compute_surface_dashboards(db_session)
        s = next(s for s in surfaces if s.surface == "ingestion")
        assert s.status == STATUS_DEGRADED


class TestJobsSurface:
    def test_no_terminal_jobs_unknown(self, db_session: Session) -> None:
        _wipe(db_session, "pipeline_runs")
        surfaces = compute_surface_dashboards(db_session)
        s = next(s for s in surfaces if s.surface == "jobs")
        assert s.status == STATUS_UNKNOWN

    def test_failed_jobs_break_rate(self, db_session: Session, project: Project) -> None:
        _wipe(db_session, "pipeline_runs")
        for i in range(8):
            db_session.add(
                PipelineRun(
                    project_id=project.id,
                    pipeline_type="entity_extraction",
                    status="success",
                )
            )
        for i in range(2):
            db_session.add(
                PipelineRun(
                    project_id=project.id,
                    pipeline_type="entity_extraction",
                    status="failed",
                )
            )
        db_session.commit()
        # 80% success — well below either floor.
        surfaces = compute_surface_dashboards(db_session)
        s = next(s for s in surfaces if s.surface == "jobs")
        assert s.status == STATUS_BREACHED


class TestUnavailableSurfaces:
    def test_api_latency_marked_unavailable(self, db_session: Session) -> None:
        surfaces = compute_surface_dashboards(db_session)
        s = next(s for s in surfaces if s.surface == "api_latency")
        assert s.available is False
        assert s.measured == "instrumentation pending"

    def test_search_marked_unavailable(self, db_session: Session) -> None:
        surfaces = compute_surface_dashboards(db_session)
        s = next(s for s in surfaces if s.surface == "search")
        assert s.available is False

class TestEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/slo/dashboards")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/slo/dashboards")
        assert res.status_code == 403

    def test_returns_every_surface(self, admin_client: TestClient) -> None:
        res = admin_client.get("/api/admin/slo/dashboards")
        assert res.status_code == 200
        body = res.json()
        names = {s["surface"] for s in body["surfaces"]}
        assert {
            "ingestion",
            "jobs",
            "realtime",
            "api",
            "api_latency",
            "search",
        } == names
