"""Integration + unit tests for transform metering."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.modules.transforms.metering as metering
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform
from backend.models.transforms.usage_events import TransformUsageEvent
from backend.tests.support.owner_privileges import schema_owner

pytestmark = pytest.mark.integration


def _seed_transform(
    db_session: Session,
    project: Project,
    *,
    kind: str = "sql",
    source_code: str = "SELECT 1",
) -> Transform:
    t = Transform(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=f"t-{uuid.uuid4().hex[:6]}",
        kind=kind,
        source_code=source_code,
    )
    db_session.add(t)
    db_session.commit()
    db_session.refresh(t)
    return t


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class TestRecordUsageEvent:
    def test_record_inserts_row(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(db_session, project)
        event = metering.record_usage_event(
            db_session,
            transform=t,
            kind="sql",
            outcome="success",
            duration_ms=42,
            output_row_count=10,
        )
        db_session.commit()
        db_session.refresh(event)
        assert event.transform_id == t.id
        assert event.project_id == t.project_id
        assert event.outcome == "success"
        assert event.duration_ms == 42
        assert event.output_row_count == 10
        # tenant_id inherited from the parent transform.
        assert event.tenant_id == t.tenant_id

    def test_record_inherits_tenant_id(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Usage events copy ``tenant_id`` from their parent transform
        at write time so per-tenant rollups don't need a join back to
        ``transforms`` and remain queryable without a backfill."""
        t = _seed_transform(db_session, project)
        # Stamp a tenant_id on the transform manually.
        custom_tenant = uuid.uuid4()
        t.tenant_id = custom_tenant
        db_session.add(t)
        db_session.commit()
        event = metering.record_usage_event(
            db_session,
            transform=t,
            kind="python",
            outcome="success",
            duration_ms=1,
        )
        db_session.commit()
        db_session.refresh(event)
        assert event.tenant_id == custom_tenant


class TestSummarizeTransformUsage:
    def test_empty_period_zero_counts(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Never raises on a transform with no history — UI
        tiles depend on this wire shape."""
        t = _seed_transform(db_session, project)
        summary = metering.summarize_transform_usage(
            db_session, t.id, since=_utcnow() - timedelta(days=30)
        )
        assert summary.total_runs == 0
        assert summary.success_runs == 0
        assert summary.error_runs == 0
        assert summary.avg_duration_ms == 0
        assert summary.total_duration_ms == 0
        assert summary.total_output_rows == 0
        assert summary.last_run_at is None

    def test_aggregates_correctly(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(db_session, project)
        # 2 success @ 100ms with 5 rows each + 1 error @ 50ms.
        for _ in range(2):
            metering.record_usage_event(
                db_session,
                transform=t,
                kind="sql",
                outcome="success",
                duration_ms=100,
                output_row_count=5,
            )
        metering.record_usage_event(
            db_session,
            transform=t,
            kind="sql",
            outcome="error",
            duration_ms=50,
        )
        db_session.commit()
        summary = metering.summarize_transform_usage(
            db_session, t.id, since=_utcnow() - timedelta(days=30)
        )
        assert summary.total_runs == 3
        assert summary.success_runs == 2
        assert summary.error_runs == 1
        assert summary.total_duration_ms == 250
        assert summary.avg_duration_ms == 83  # 250/3 = 83.3 → round to 83
        assert summary.total_output_rows == 10
        assert summary.last_run_at is not None

    def test_since_window_excludes_old_events(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Old rows outside the window must NOT contribute. We
        write a row + manually backdate emitted_at via direct
        SQL since the helper always stamps utcnow()."""
        from sqlalchemy import text

        t = _seed_transform(db_session, project)
        old_event = metering.record_usage_event(
            db_session,
            transform=t,
            kind="sql",
            outcome="success",
            duration_ms=999,
            output_row_count=999,
        )
        db_session.commit()
        # Backdate the row 100 days into the past.
        db_session.execute(
            text("UPDATE transform_usage_events SET emitted_at = :ts WHERE id = :id"),
            {"ts": _utcnow() - timedelta(days=100), "id": old_event.id},
        )
        db_session.commit()
        # Window excludes >30 days → backdated row not counted.
        summary = metering.summarize_transform_usage(
            db_session, t.id, since=_utcnow() - timedelta(days=30)
        )
        assert summary.total_runs == 0


class TestSummarizeProjectUsage:
    def test_breakdown_sorted_by_duration_desc(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Heaviest cost-attributors at the top so admin UI
        doesn't need client-side sort."""
        t1 = _seed_transform(db_session, project)
        t2 = _seed_transform(db_session, project)
        # t2 costs more total wall-clock.
        metering.record_usage_event(
            db_session,
            transform=t1,
            kind="sql",
            outcome="success",
            duration_ms=10,
            output_row_count=1,
        )
        metering.record_usage_event(
            db_session,
            transform=t2,
            kind="sql",
            outcome="success",
            duration_ms=100,
            output_row_count=2,
        )
        db_session.commit()
        summary = metering.summarize_project_usage(
            db_session, project.id, since=_utcnow() - timedelta(days=30)
        )
        assert summary.total_runs == 2
        assert len(summary.per_transform) == 2
        assert summary.per_transform[0]["transform_id"] == t2.id  # highest first
        assert summary.per_transform[1]["transform_id"] == t1.id


class TestRecordUsageEventIsolated:
    def test_no_factory_is_silent_noop(self) -> None:
        """Without a registered factory the helper must NOT
        raise — production sets the factory at startup; tests
        and standalone scripts that don't need metering shouldn't
        be forced to register one."""
        # Save + clear the factory so a session-wide registration
        # from a fixture doesn't mask the no-op path.
        original = metering._session_factory
        metering.set_session_factory(None)
        try:
            metering.record_usage_event_isolated(
                transform_id=uuid.uuid4(),
                project_id=uuid.uuid4(),
                tenant_id=None,
                kind="sql",
                outcome="success",
                duration_ms=1,
            )
        finally:
            metering.set_session_factory(original)

    def test_isolated_calls_factory(
        self,
        db_session: Session,
        project: Project,
        session_factory,
    ) -> None:
        """The isolated helper opens a session via the
        registered factory + writes. (True rollback-survival
        semantics are covered by the executor end-to-end tests
        below — the test infra's savepoint isolation makes a
        unit-level survival test meaningless here.)"""
        from sqlmodel import select

        t = _seed_transform(db_session, project)
        original = metering._session_factory
        metering.set_session_factory(session_factory)
        try:
            metering.record_usage_event_isolated(
                transform_id=t.id,
                project_id=t.project_id,
                tenant_id=t.tenant_id,
                kind="sql",
                outcome="error",
                duration_ms=7,
            )
            db_session.expire_all()
            rows = list(
                db_session.scalars(
                    select(TransformUsageEvent).where(TransformUsageEvent.transform_id == t.id)
                )
            )
            assert len(rows) == 1
            assert rows[0].outcome == "error"
            assert rows[0].duration_ms == 7
        finally:
            metering.set_session_factory(original)


class TestPerTransformUsageEndpoint:
    def test_get_usage_200(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(db_session, project)
        metering.record_usage_event(
            db_session,
            transform=t,
            kind="sql",
            outcome="success",
            duration_ms=100,
            output_row_count=5,
        )
        db_session.commit()
        res = admin_client.get(f"/api/transforms/{t.id}/usage")
        assert res.status_code == 200
        body = res.json()
        assert body["total_runs"] == 1
        assert body["success_runs"] == 1
        assert body["since_days"] == 30

    def test_unknown_transform_404(
        self,
        admin_client: TestClient,
    ) -> None:
        res = admin_client.get(f"/api/transforms/{uuid.uuid4()}/usage")
        assert res.status_code == 404

    def test_since_days_validation(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(db_session, project)
        # Out-of-range since_days → 422.
        bad = admin_client.get(f"/api/transforms/{t.id}/usage?since_days=0")
        assert bad.status_code == 422
        too_long = admin_client.get(f"/api/transforms/{t.id}/usage?since_days=400")
        assert too_long.status_code == 422


class TestAdminProjectUsageEndpoint:
    def test_admin_get_returns_breakdown(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(db_session, project)
        metering.record_usage_event(
            db_session,
            transform=t,
            kind="python",
            outcome="success",
            duration_ms=200,
            output_row_count=3,
        )
        db_session.commit()
        res = admin_client.get(f"/api/admin/transforms/usage?project_id={project.id}")
        assert res.status_code == 200
        body = res.json()
        assert body["total_runs"] == 1
        assert body["total_duration_ms"] == 200
        assert len(body["per_transform"]) == 1
        assert body["per_transform"][0]["transform_id"] == str(t.id)

    def test_non_admin_rejected(
        self,
        user_client: TestClient,
        project: Project,
    ) -> None:
        res = user_client.get(f"/api/admin/transforms/usage?project_id={project.id}")
        # require_admin returns 403 (or 401 for non-authed in some
        # configs); either is correct rejection.
        assert res.status_code in (401, 403)

    def test_unknown_project_404_not_zero_summary(
        self,
        admin_client: TestClient,
    ) -> None:
        """Admin token + well-formed but non-existent project_id
        must 404. Anti-enumeration: without this, an admin
        could probe whether project UUIDs exist by observing
        200/zero vs 200/non-zero responses."""
        res = admin_client.get(f"/api/admin/transforms/usage?project_id={uuid.uuid4()}")
        assert res.status_code == 404


class TestSqlExecutorMetering:
    """End-to-end through the SQL executor: success path
    records an event with outcome=success + matching row_count."""

    def test_sql_run_records_success_event(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        session_factory,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        from sqlalchemy import text
        from sqlmodel import select

        import backend.core.transforms.sql.executor as sql_executor
        from backend.core.security.sql_safety import build_data_table_name

        def _reject_isolated_success(**_kwargs) -> None:
            raise AssertionError("successful transform metering must use the caller transaction")

        monkeypatch.setattr(
            sql_executor,
            "record_usage_event_isolated",
            _reject_isolated_success,
        )

        original = metering._session_factory
        metering.set_session_factory(session_factory)
        upstream_pg = build_data_table_name(project.id, "meter_up")
        try:
            with schema_owner(db_session):
                db_session.execute(text(f'CREATE TABLE "{upstream_pg}" (id INT)'))
            db_session.execute(text(f'INSERT INTO "{upstream_pg}" (id) VALUES (1), (2), (3)'))
            db_session.commit()
            res = admin_client.post(
                "/api/transforms",
                json={
                    "project_id": str(project.id),
                    "display_name": "meter_sql",
                    "kind": "sql",
                    "source_code": f'SELECT * FROM "{upstream_pg}"',
                },
            )
            assert res.status_code == 201, res.text
            transform_id = uuid.UUID(res.json()["id"])
            run_res = admin_client.post(f"/api/transforms/{transform_id}/run")
            assert run_res.status_code == 201, run_res.text

            # Verify the metering event landed.
            db_session.expire_all()
            rows = list(
                db_session.scalars(
                    select(TransformUsageEvent).where(
                        TransformUsageEvent.transform_id == transform_id
                    )
                )
            )
            assert len(rows) == 1
            assert rows[0].outcome == "success"
            assert rows[0].kind == "sql"
            assert rows[0].duration_ms >= 0
            assert rows[0].output_row_count == 3
        finally:
            metering.set_session_factory(original)
            with schema_owner(db_session):
                db_session.execute(text(f'DROP TABLE IF EXISTS "{upstream_pg}"'))
            db_session.commit()

    def test_python_run_records_error_event_on_validation_failure(
        self,
        admin_client: TestClient,
        db_session: Session,
        project: Project,
        session_factory,
    ) -> None:
        """Exercise metering on an input-resolution error.

        The transform is valid at create time, then its upstream
        table is deleted to simulate drift before a run.
        """
        from sqlmodel import select

        original = metering._session_factory
        metering.set_session_factory(session_factory)
        try:
            from backend.core.security.sql_safety import build_data_table_name

            input_table = DataTable(
                id=uuid.uuid4(),
                project_id=project.id,
                display_name="meter_py_err_source",
                pg_table_name=build_data_table_name(project.id, "meter_py_err_source"),
                columns=[{"name": "id", "type": "INTEGER"}],
                row_count=0,
                source_filename="meter_py_err_source.csv",
            )
            db_session.add(input_table)
            db_session.commit()
            res = admin_client.post(
                "/api/transforms",
                json={
                    "project_id": str(project.id),
                    "display_name": "meter_py_err",
                    "kind": "python",
                    "source_code": "def transform(inputs):\n    return inputs['src']\n",
                    "inputs": [{"name": "src", "id": str(input_table.id), "kind": "datatable"}],
                },
            )
            assert res.status_code == 201, res.text
            transform_id = uuid.UUID(res.json()["id"])

            db_session.delete(input_table)
            db_session.commit()

            run_res = admin_client.post(f"/api/transforms/{transform_id}/run")
            assert run_res.status_code == 400

            db_session.expire_all()
            stmt = select(TransformUsageEvent).where(
                TransformUsageEvent.transform_id == transform_id
            )
            rows = list(db_session.scalars(stmt))
            assert len(rows) == 1
            assert rows[0].outcome == "error"
            assert rows[0].kind == "python"
            assert rows[0].output_row_count is None
            assert rows[0].project_id == project.id
        finally:
            metering.set_session_factory(original)
