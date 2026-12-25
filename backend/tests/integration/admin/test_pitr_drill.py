"""Integration tests for the PITR restore-drill verifier.

Two layers:
  - The verify wrapper itself (``verify_restored_database``) runs
    against the test Postgres instance so the SQL-side queries are
    exercised end-to-end.
  - The admin endpoints expose drill history; tested with the same
    admin_client / user_client fixtures the rest of the admin
    surface uses.

The bash orchestration script + CLI subcommands aren't covered
here — they're exercised in operator smoke tests.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import Engine, create_engine, text
from sqlmodel import Session

import backend.core.ops.pitr_drill as pitr_drill
from backend.models.access.users import User
from backend.models.operations.pitr_restore_drills import (
    SOURCE_MANUAL,
    SOURCE_SCHEDULED,
    STATUS_CANCELLED,
    STATUS_FAILURE,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    PitrRestoreDrill,
)

pytestmark = pytest.mark.integration


@pytest.fixture
def emptied_alembic_version(database_url: str, engine: Engine) -> Iterator[str]:
    """Empty ``alembic_version`` for one test, then put its rows back.

    The database is shared with the tests that run afterwards, and product code
    reads the schema revision from this table.
    """
    owner = create_engine(database_url)
    with owner.begin() as conn:
        rows = conn.execute(text("SELECT version_num FROM alembic_version")).scalars().all()
        conn.execute(text("DELETE FROM alembic_version"))
    try:
        yield database_url
    finally:
        with owner.begin() as conn:
            for row in rows:
                conn.execute(
                    text("INSERT INTO alembic_version (version_num) VALUES (:row)"), {"row": row}
                )
        owner.dispose()


# ---------------------------------------------------------------------------
# Wrapper (verify_restored_database) — exercises real SQL
# ---------------------------------------------------------------------------


class TestVerifyRestoredDatabase:
    def test_against_test_database(
        self,
        database_url: str,
        # db_session pulls in the engine fixture which creates schema.
        db_session: Session,
    ) -> None:
        # The verify wrapper opens its own engine, so it sees only
        # what's COMMITTED — not the savepoint-rolled-back fixture
        # data. Seed a user row through the SQLModel (so all NOT NULL
        # columns get filled), commit it, then clean up.
        engine = create_engine(database_url)
        with Session(engine) as seed:
            user = User(
                email="pitr-drill-test@x.test",
                display_name="pitr drill",
                hashed_password="x",
                is_admin=False,
            )
            seed.add(user)
            seed.commit()
            seeded_id = user.id

        try:
            result = pitr_drill.verify_restored_database(database_url)

            names = {c.name for c in result.checks}
            assert {
                "alembic_version_table",
                "alembic_head_match",
                "core_tables",
                "users_nonempty",
                "pg_catalog",
            }.issubset(names)

            by_name = {c.name: c for c in result.checks}
            with Session(engine) as reader:
                revision = reader.scalar(text("SELECT version_num FROM alembic_version"))
            assert result.alembic_revision == revision
            assert by_name["alembic_head_match"].detail == f"matches local head {revision}"
            assert result.passed is True
            assert by_name["alembic_version_table"].passed is True
            assert by_name["core_tables"].passed is True
            assert by_name["pg_catalog"].passed is True
            assert by_name["users_nonempty"].passed is True
        finally:
            with Session(engine) as cleanup:
                cleanup.execute(
                    text("DELETE FROM users WHERE id = :id"),
                    {"id": str(seeded_id)},
                )
                cleanup.commit()
            engine.dispose()

    def test_empty_alembic_version_table_fails(self, emptied_alembic_version: str) -> None:
        result = pitr_drill.verify_restored_database(emptied_alembic_version)
        assert result.passed is False
        by_name = {c.name: c for c in result.checks}
        assert by_name["alembic_version_table"].passed is False

    def test_unreachable_url_returns_engine_error(self) -> None:
        # Port that nothing is listening on. The wrapper must capture
        # the connect failure rather than raising it.
        result = pitr_drill.verify_restored_database("postgresql://nobody:nobody@127.0.0.1:1/none")
        assert result.passed is False
        assert result.error is not None or any(not c.passed for c in result.checks)


# ---------------------------------------------------------------------------
# Drill row lifecycle
# ---------------------------------------------------------------------------


class TestRecordDrillLifecycle:
    def test_start_then_finish_success(self, db_session: Session) -> None:
        row = pitr_drill.record_drill_start(
            db_session,
            actor_user_id=None,
            source=SOURCE_MANUAL,
        )
        assert row.status == STATUS_RUNNING
        assert row.started_at is not None
        assert row.finished_at is None

        # Build a passing VerifyResult by hand so we don't depend on
        # an actual restore.
        result = pitr_drill.VerifyResult(
            passed=True,
            alembic_revision="0152abc12345",
            user_count=3,
            project_count=5,
            document_count=42,
            checks=[
                pitr_drill.VerifyCheck("alembic_version_table", True, "0152abc12345"),
                pitr_drill.VerifyCheck("alembic_head_match", True),
                pitr_drill.VerifyCheck("core_tables", True),
                pitr_drill.VerifyCheck("users_nonempty", True, "observed 3 rows"),
                pitr_drill.VerifyCheck("pg_catalog", True),
            ],
        )
        pitr_drill.record_drill_finish(db_session, row.id, result=result)

        db_session.expire_all()
        refreshed = db_session.get(PitrRestoreDrill, row.id)
        assert refreshed is not None
        assert refreshed.status == STATUS_SUCCESS
        assert refreshed.finished_at is not None
        assert refreshed.user_count == 3
        assert refreshed.error_text is None

    def test_failure_summary_is_captured(self, db_session: Session) -> None:
        row = pitr_drill.record_drill_start(
            db_session,
            actor_user_id=None,
            source=SOURCE_SCHEDULED,
        )
        result = pitr_drill.VerifyResult(
            passed=False,
            alembic_revision=None,
            checks=[
                pitr_drill.VerifyCheck(
                    "alembic_version_table",
                    False,
                    "alembic_version table is empty",
                ),
                pitr_drill.VerifyCheck("core_tables", True),
            ],
        )
        pitr_drill.record_drill_finish(db_session, row.id, result=result)

        db_session.expire_all()
        refreshed = db_session.get(PitrRestoreDrill, row.id)
        assert refreshed is not None
        assert refreshed.status == STATUS_FAILURE
        # Failure summary must mention the failed check by name + detail.
        assert "alembic_version_table" in (refreshed.error_text or "")
        assert "alembic_version table is empty" in (refreshed.error_text or "")

    def test_invalid_source_rejected(self, db_session: Session) -> None:
        with pytest.raises(ValueError):
            pitr_drill.record_drill_start(db_session, actor_user_id=None, source="invalid")

    def test_missing_drill_row_finalize_does_not_raise(self, db_session: Session) -> None:
        # If the row was deleted between start and finish (operator
        # cleanup, race condition), record_drill_finish must not
        # crash the calling script — log and continue.
        bogus = uuid.uuid4()
        result = pitr_drill.VerifyResult(passed=True)
        pitr_drill.record_drill_finish(db_session, bogus, result=result)

    def test_cancel_queued_drill(self, db_session: Session) -> None:
        row = pitr_drill.record_drill_start(
            db_session,
            actor_user_id=None,
            source=SOURCE_MANUAL,
            status=STATUS_QUEUED,
        )

        cancelled = pitr_drill.cancel_drill(db_session, row.id)

        assert cancelled is not None
        assert cancelled.status == STATUS_CANCELLED
        assert cancelled.finished_at is not None
        assert cancelled.progress_phase == "cancelled"
        assert "cancelled" in (cancelled.error_text or "")

    def test_finish_does_not_resurrect_cancelled_drill(self, db_session: Session) -> None:
        row = pitr_drill.record_drill_start(
            db_session,
            actor_user_id=None,
            source=SOURCE_MANUAL,
            status=STATUS_RUNNING,
        )
        pitr_drill.cancel_drill(db_session, row.id)

        pitr_drill.record_drill_finish(
            db_session,
            row.id,
            result=pitr_drill.VerifyResult(passed=True),
        )

        db_session.expire_all()
        refreshed = db_session.get(PitrRestoreDrill, row.id)
        assert refreshed is not None
        assert refreshed.status == STATUS_CANCELLED


class TestListDrills:
    def test_orders_newest_first(self, db_session: Session) -> None:
        old = PitrRestoreDrill(
            status=STATUS_SUCCESS,
            started_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
            finished_at=datetime(2025, 1, 1, tzinfo=timezone.utc),
            source=SOURCE_SCHEDULED,
        )
        new = PitrRestoreDrill(
            status=STATUS_SUCCESS,
            started_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
            finished_at=datetime(2026, 5, 1, tzinfo=timezone.utc),
            source=SOURCE_SCHEDULED,
        )
        db_session.add(old)
        db_session.add(new)
        db_session.commit()

        drills = pitr_drill.list_drills(db_session, limit=10)
        # 'new' must appear before 'old' in the listing.
        ids = [d.id for d in drills]
        assert ids.index(new.id) < ids.index(old.id)

    def test_limit_must_be_positive(self, db_session: Session) -> None:
        with pytest.raises(ValueError):
            pitr_drill.list_drills(db_session, limit=0)


# ---------------------------------------------------------------------------
# Admin endpoints
# ---------------------------------------------------------------------------


class TestRestoreDrillEndpoints:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/dr/restore-drills")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/dr/restore-drills")
        assert res.status_code == 403

    def test_lists_drills(self, admin_client: TestClient, db_session: Session) -> None:
        row = PitrRestoreDrill(
            status=STATUS_SUCCESS,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
            base_backup_name="base_drill_test",
            restored_alembic_revision="0152abc12345",
            user_count=7,
            project_count=11,
            document_count=99,
            source=SOURCE_SCHEDULED,
        )
        db_session.add(row)
        db_session.commit()

        res = admin_client.get("/api/admin/dr/restore-drills")
        assert res.status_code == 200
        body = res.json()
        names = [d["base_backup_name"] for d in body["drills"]]
        assert "base_drill_test" in names

    def test_get_single_drill(self, admin_client: TestClient, db_session: Session) -> None:
        row = PitrRestoreDrill(
            status=STATUS_FAILURE,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
            error_text="alembic_version_table: empty",
            source=SOURCE_MANUAL,
        )
        db_session.add(row)
        db_session.commit()

        res = admin_client.get(f"/api/admin/dr/restore-drills/{row.id}")
        assert res.status_code == 200
        body = res.json()
        assert body["id"] == str(row.id)
        assert body["status"] == STATUS_FAILURE
        assert "alembic_version_table" in (body["error_text"] or "")

    def test_get_unknown_drill_404(self, admin_client: TestClient) -> None:
        res = admin_client.get(f"/api/admin/dr/restore-drills/{uuid.uuid4()}")
        assert res.status_code == 404

    def test_trigger_requires_configured_command(
        self,
        admin_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr("backend.api.admin_dr.settings.pitr_drill_command", "")

        res = admin_client.post("/api/admin/dr/restore-drills/run")

        assert res.status_code == 503
        assert "LODGE_PITR_DRILL_COMMAND" in res.json()["detail"]

    def test_trigger_rejects_concurrent_drill(
        self,
        admin_client: TestClient,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        monkeypatch.setattr(
            "backend.api.admin_dr.settings.pitr_drill_command",
            "echo should-not-run",
        )
        db_session.add(PitrRestoreDrill(status=STATUS_RUNNING, source=SOURCE_MANUAL))
        db_session.commit()

        res = admin_client.post("/api/admin/dr/restore-drills/run")

        assert res.status_code == 409
        assert "already running" in res.json()["detail"]

    def test_trigger_runs_configured_command(
        self,
        admin_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls: list[dict] = []

        def fake_enqueue(**kwargs):
            calls.append(kwargs)

        monkeypatch.setattr(
            "backend.api.admin_dr.settings.pitr_drill_command",
            "echo drill",
        )
        monkeypatch.setattr("backend.api.admin_dr._enqueue_pitr_drill", fake_enqueue)

        res = admin_client.post("/api/admin/dr/restore-drills/run")

        assert res.status_code == 202, res.text
        assert res.json()["started"] is True
        body = res.json()
        assert body["drill"]["status"] == STATUS_QUEUED
        assert len(calls) == 1
        assert calls[0]["command"] == "echo drill"
        assert str(calls[0]["drill_id"]) == body["drill"]["id"]

    def test_cancel_queued_drill(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        row = PitrRestoreDrill(status=STATUS_QUEUED, source=SOURCE_MANUAL)
        db_session.add(row)
        db_session.commit()

        res = admin_client.post(f"/api/admin/dr/restore-drills/{row.id}/cancel")

        assert res.status_code == 202, res.text
        body = res.json()
        assert body["cancelled"] is True
        assert body["drill"]["status"] == STATUS_CANCELLED
        db_session.expire_all()
        refreshed = db_session.get(PitrRestoreDrill, row.id)
        assert refreshed is not None
        assert refreshed.status == STATUS_CANCELLED

    def test_cancel_terminal_drill_rejected(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        row = PitrRestoreDrill(status=STATUS_SUCCESS, source=SOURCE_MANUAL)
        db_session.add(row)
        db_session.commit()

        res = admin_client.post(f"/api/admin/dr/restore-drills/{row.id}/cancel")

        assert res.status_code == 409
