"""Integration tests for the object-storage restore drill.

Two layers:
  - The wrapper itself runs against the real test Postgres + the
    real local-FS object-storage backend. We seed Document rows
    with original_blob_key pointing at on-disk files we wrote
    ourselves, then assert the drill picks them up.
  - The admin endpoint exposes drill history and is exercised
    with the same admin_client / user_client fixtures the rest
    of the admin surface uses.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session

import backend.modules.object_storage.restore_drill as restore_drill
from backend.models.access.users import User
from backend.models.documents.documents import Document
from backend.models.operations.object_storage_restore_drills import (
    SOURCE_MANUAL,
    SOURCE_SCHEDULED,
    STATUS_CANCELLED,
    STATUS_FAILURE,
    STATUS_QUEUED,
    STATUS_RUNNING,
    STATUS_SUCCESS,
    ObjectStorageRestoreDrill,
)
from backend.modules.object_storage.factory import get_object_storage

pytestmark = pytest.mark.integration


def _seed_blob(session: Session, admin_user: User, *, key: str, data: bytes) -> Document:
    """Write ``data`` at ``key`` via the real backend and return the
    Document row pointing at it."""
    backend = get_object_storage()
    backend.put(key, data)
    doc = Document(
        title="drill-test",
        source_path=f"local://{key}",
        mime_type="application/octet-stream",
        owner_id=admin_user.id,
        original_blob_key=key,
    )
    session.add(doc)
    session.commit()
    session.refresh(doc)
    return doc


def _cleanup_blob(key: str) -> None:
    try:
        get_object_storage().delete(key)
    except Exception:  # noqa: BLE001
        pass


# ---------------------------------------------------------------------------
# Wrapper — exercises real backend.put / get
# ---------------------------------------------------------------------------


class TestRunDrill:
    def test_no_documents_with_blobs_returns_zero_size_success(self, db_session: Session) -> None:
        # The clean test DB has no rows yet — drill must report
        # sample_size=0 + passed=True so the row is durable
        # evidence that the drill ran but had nothing to test.
        result = restore_drill.run_drill(db_session)
        assert result.sample_size == 0
        assert result.passed is True
        assert result.error is None

    def test_happy_path_reads_seeded_blob(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        # Use a unique key so the seed doesn't collide across reruns.
        key = f"drill-test-{uuid.uuid4().hex}.bin"
        _seed_blob(db_session, admin_user, key=key, data=b"non-empty bytes")
        try:
            result = restore_drill.run_drill(db_session, sample_size=5)
            assert result.passed is True
            assert result.sample_size >= 1
            assert result.success_count >= 1
            assert result.failure_count == 0
        finally:
            _cleanup_blob(key)

    def test_missing_blob_records_failure(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        # Seed a Document pointing at a blob key that does NOT exist
        # in the backend. The drill must record a failure with a
        # meaningful reason.
        doc = Document(
            title="ghost",
            source_path="local://does-not-exist",
            mime_type="application/octet-stream",
            owner_id=admin_user.id,
            original_blob_key=f"missing-{uuid.uuid4().hex}.bin",
        )
        db_session.add(doc)
        db_session.commit()

        result = restore_drill.run_drill(db_session, sample_size=1)
        assert result.failure_count >= 1
        assert result.passed is False
        # Reason text must point at the not-found case.
        reasons = " ".join(fk.reason for fk in result.failed_keys)
        assert "not found" in reasons.lower()

    def test_invalid_sample_size_rejected(self, db_session: Session) -> None:
        with pytest.raises(ValueError):
            restore_drill.run_drill(db_session, sample_size=0)
        with pytest.raises(ValueError):
            restore_drill.run_drill(db_session, sample_size=10_000)

    def test_cancel_before_sampling_returns_cancelled_error(
        self,
        db_session: Session,
    ) -> None:
        result = restore_drill.run_drill(db_session, should_cancel=lambda: True)

        assert result.passed is False
        assert result.sample_size == 0
        assert result.error == "cancelled before sampling"

    def test_progress_callback_reports_phases(
        self,
        db_session: Session,
        admin_user: User,
    ) -> None:
        key = f"drill-test-{uuid.uuid4().hex}.bin"
        _seed_blob(db_session, admin_user, key=key, data=b"non-empty bytes")
        phases: list[tuple[str, str]] = []
        try:
            result = restore_drill.run_drill(
                db_session,
                sample_size=1,
                progress=lambda phase, message: phases.append((phase, message)),
            )
        finally:
            _cleanup_blob(key)

        assert result.passed is True
        assert [phase for phase, _message in phases] == [
            "sampling",
            "opening_backend",
            "probing_objects",
        ]

    def test_per_blob_timeout(self) -> None:
        # A backend whose get() hangs must not pin the drill in
        # 'running' forever. _probe_blob's signature only touches
        # ``.get(key)``, so a duck-typed stub is sufficient — no
        # need to satisfy the full ObjectStorageBackend ABC.
        import time as _time
        from types import SimpleNamespace

        def _hanging_get(_key: str) -> bytes:
            _time.sleep(60)
            return b""

        stub = SimpleNamespace(get=_hanging_get)

        # Pass timeout_seconds=1 so the test finishes quickly;
        # production default is 30s.
        reason = restore_drill._probe_blob(
            stub,  # type: ignore[arg-type]
            "any-key",
            timeout_seconds=1,
        )
        assert reason is not None
        assert "timed out" in reason


# ---------------------------------------------------------------------------
# Drill row lifecycle
# ---------------------------------------------------------------------------


class TestDrillRowLifecycle:
    def test_start_then_finish_success(self, db_session: Session) -> None:
        row = restore_drill.record_drill_start(db_session, actor_user_id=None, source=SOURCE_MANUAL)
        result = restore_drill.DrillResult(sample_size=3, success_count=3, failure_count=0)
        restore_drill.record_drill_finish(db_session, row.id, result=result)

        db_session.expire_all()
        refreshed = db_session.get(ObjectStorageRestoreDrill, row.id)
        assert refreshed is not None
        assert refreshed.status == STATUS_SUCCESS
        assert refreshed.sample_size == 3
        assert refreshed.success_count == 3
        assert refreshed.failure_count == 0
        assert refreshed.failed_keys is None

    def test_failure_persists_failed_keys(self, db_session: Session) -> None:
        row = restore_drill.record_drill_start(
            db_session, actor_user_id=None, source=SOURCE_SCHEDULED
        )
        result = restore_drill.DrillResult(
            sample_size=2,
            success_count=1,
            failure_count=1,
            failed_keys=[restore_drill.FailedKey(key="bad/key", reason="object not found")],
        )
        restore_drill.record_drill_finish(db_session, row.id, result=result)

        db_session.expire_all()
        refreshed = db_session.get(ObjectStorageRestoreDrill, row.id)
        assert refreshed is not None
        assert refreshed.status == STATUS_FAILURE
        assert refreshed.failed_keys == [{"key": "bad/key", "reason": "object not found"}]

    def test_invalid_source_rejected(self, db_session: Session) -> None:
        with pytest.raises(ValueError):
            restore_drill.record_drill_start(db_session, actor_user_id=None, source="invalid")

    def test_missing_drill_row_finalize_does_not_raise(self, db_session: Session) -> None:
        bogus = uuid.uuid4()
        result = restore_drill.DrillResult(sample_size=0)
        # Must log + bail rather than crash the calling script.
        restore_drill.record_drill_finish(db_session, bogus, result=result)

    def test_cancel_queued_drill(self, db_session: Session) -> None:
        row = restore_drill.record_drill_start(
            db_session,
            actor_user_id=None,
            source=SOURCE_MANUAL,
            status=STATUS_QUEUED,
        )

        cancelled = restore_drill.cancel_drill(db_session, row.id)

        assert cancelled is not None
        assert cancelled.status == STATUS_CANCELLED
        assert cancelled.finished_at is not None
        assert cancelled.progress_phase == "cancelled"
        assert cancelled.error_text is not None
        assert "cancelled" in cancelled.error_text.lower()

    def test_finish_does_not_revive_cancelled_drill(self, db_session: Session) -> None:
        row = restore_drill.record_drill_start(
            db_session,
            actor_user_id=None,
            source=SOURCE_MANUAL,
            status=STATUS_QUEUED,
        )
        restore_drill.cancel_drill(db_session, row.id)

        result = restore_drill.DrillResult(sample_size=1, success_count=1)
        restore_drill.record_drill_finish(db_session, row.id, result=result)

        db_session.expire_all()
        refreshed = db_session.get(ObjectStorageRestoreDrill, row.id)
        assert refreshed is not None
        assert refreshed.status == STATUS_CANCELLED
        assert refreshed.sample_size is None
        assert refreshed.success_count is None


# ---------------------------------------------------------------------------
# Admin endpoint
# ---------------------------------------------------------------------------


class TestRestoreDrillEndpoint:
    def test_unauthenticated_rejected(self, client: TestClient) -> None:
        res = client.get("/api/admin/dr/object-storage/restore-drills")
        assert res.status_code in (401, 403)

    def test_non_admin_rejected(self, user_client: TestClient) -> None:
        res = user_client.get("/api/admin/dr/object-storage/restore-drills")
        assert res.status_code == 403

    def test_lists_drills(self, admin_client: TestClient, db_session: Session) -> None:
        row = ObjectStorageRestoreDrill(
            status=STATUS_SUCCESS,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
            sample_size=10,
            success_count=10,
            failure_count=0,
            source=SOURCE_SCHEDULED,
        )
        db_session.add(row)
        db_session.commit()

        res = admin_client.get("/api/admin/dr/object-storage/restore-drills")
        assert res.status_code == 200, res.text
        body = res.json()
        ids = [d["id"] for d in body["drills"]]
        assert str(row.id) in ids

    def test_admin_can_trigger_drill(
        self,
        admin_client: TestClient,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        calls: list[dict] = []

        def fake_enqueue(**kwargs):
            calls.append(kwargs)

        monkeypatch.setattr(
            "backend.api.admin_dr.object_storage_drills._enqueue_object_storage_drill",
            fake_enqueue,
        )

        res = admin_client.post("/api/admin/dr/object-storage/restore-drills")

        assert res.status_code == 202, res.text
        body = res.json()
        assert body["status"] == STATUS_QUEUED
        assert len(calls) == 1
        assert str(calls[0]["drill_id"]) == body["id"]

        listed = admin_client.get("/api/admin/dr/object-storage/restore-drills")
        assert listed.status_code == 200
        latest = listed.json()["drills"][0]
        assert latest["id"] == body["id"]
        assert latest["status"] == STATUS_QUEUED

    def test_trigger_rejects_concurrent_drill(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        db_session.add(
            ObjectStorageRestoreDrill(
                status=STATUS_RUNNING,
                source=SOURCE_MANUAL,
            )
        )
        db_session.commit()

        res = admin_client.post("/api/admin/dr/object-storage/restore-drills")

        assert res.status_code == 409
        assert "already running" in res.json()["detail"]

    def test_admin_can_cancel_queued_drill(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        row = restore_drill.record_drill_start(
            db_session,
            actor_user_id=None,
            source=SOURCE_MANUAL,
            status=STATUS_QUEUED,
        )

        res = admin_client.post(
            f"/api/admin/dr/object-storage/restore-drills/{row.id}/cancel"
        )

        assert res.status_code == 202, res.text
        body = res.json()
        assert body["cancelled"] is True
        assert body["drill"]["id"] == str(row.id)
        assert body["drill"]["status"] == STATUS_CANCELLED

    def test_admin_cannot_cancel_finished_drill(
        self,
        admin_client: TestClient,
        db_session: Session,
    ) -> None:
        row = ObjectStorageRestoreDrill(
            status=STATUS_SUCCESS,
            started_at=datetime.now(timezone.utc),
            finished_at=datetime.now(timezone.utc),
            sample_size=1,
            success_count=1,
            failure_count=0,
            source=SOURCE_MANUAL,
        )
        db_session.add(row)
        db_session.commit()

        res = admin_client.post(
            f"/api/admin/dr/object-storage/restore-drills/{row.id}/cancel"
        )

        assert res.status_code == 409
        assert "Cannot cancel" in res.json()["detail"]
