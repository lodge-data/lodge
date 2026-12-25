"""Tests for the async datatable upload path.

Covers the async upload path of the tabular plan:

- ``POST /api/tables/upload`` returns 202 with a job_id and stages
  bytes in Redis instead of running ingest on the request thread.
- Same-content uploads short-circuit at the API with
  ``deduped=true`` + ``existing_table_id`` instead of enqueuing a
  redundant worker job.
- ``create_table_from_dataframe`` honors the dedup contract when
  called with a content_hash and a project that already has a live
  match.
- ``_psql_insert_copy`` round-trips a dataframe through the COPY
  path on a real Postgres engine.
"""

from __future__ import annotations

import io
import uuid

import pandas as pd
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.core.tables.ingestion.core import (
    append_table_from_dataframe,
    compute_content_hash,
    create_table_from_dataframe,
    find_datatable_by_content_hash,
    sanitize_and_deduplicate_columns,
)
from backend.models.connectors.ingestion_jobs import IngestionJob
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable

pytestmark = pytest.mark.integration


CSV_PROBE = b"name,age\nalice,30\nbob,25\n"
CSV_OTHER = b"name,age\ncarol,40\ndan,55\n"


@pytest.fixture
def stub_dramatiq_send(monkeypatch) -> list[dict]:
    """Capture .send() invocations on the datatable-upload actor.

    Dramatiq actors talk to a real broker by default. In tests we
    don't want a side-effecting enqueue; we want to assert the API
    handed the worker a correctly-shaped message and stop. The list
    this fixture returns collects every kwargs dict for the test
    body to assert against.
    """
    from backend.workers.ingest import process_datatable_upload

    sent: list[dict] = []

    def _capture(**kwargs):
        sent.append(kwargs)

    monkeypatch.setattr(process_datatable_upload, "send", _capture)
    return sent


def _upload(client: TestClient, project_id: uuid.UUID, body: bytes, name: str = "probe"):
    return client.post(
        "/api/tables/upload",
        files={"file": (f"{name}.csv", io.BytesIO(body), "text/csv")},
        data={"project_id": str(project_id), "display_name": name},
    )


class TestUploadEnqueueShape:
    def test_upload_returns_202_with_job_id(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        res = _upload(admin_client, project.id, CSV_PROBE, name="alpha")

        assert res.status_code == 202, res.text
        body = res.json()
        assert body["status"] == "pending"
        assert body["deduped"] is False
        assert uuid.UUID(body["job_id"])

    def test_upload_creates_ingestion_job_row(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        res = _upload(admin_client, project.id, CSV_PROBE, name="alpha")

        job_id = uuid.UUID(res.json()["job_id"])
        job = db_session.scalars(select(IngestionJob).where(IngestionJob.id == job_id)).one()
        assert job.job_type == "datatable_upload"
        assert job.project_id == project.id
        assert job.total_files == 1
        assert job.status == "pending"

    def test_upload_stages_bytes_in_redis(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        res = _upload(admin_client, project.id, CSV_PROBE, name="alpha")

        job_id = res.json()["job_id"]
        staging_key = f"datatable-upload:{job_id}".encode()
        # fakeredis stores keys as bytes; either form works for .get
        staged = redis_client.get(staging_key) or redis_client.get(f"datatable-upload:{job_id}")
        assert staged == CSV_PROBE
        # TTL must be set so a stuck staging key doesn't pin memory
        # forever; the API ships 1 hour.
        ttl = redis_client.ttl(staging_key) or redis_client.ttl(f"datatable-upload:{job_id}")
        assert 0 < ttl <= 3600

    def test_upload_enqueues_worker_actor(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        res = _upload(admin_client, project.id, CSV_PROBE, name="alpha")

        job_id = res.json()["job_id"]
        assert len(stub_dramatiq_send) == 1
        msg = stub_dramatiq_send[0]
        assert msg["job_id"] == job_id
        assert msg["staging_key"] == f"datatable-upload:{job_id}"
        assert msg["filename"] == "alpha.csv"
        assert msg["display_name"] == "alpha"
        # Content hash is computed at the API and threaded through so
        # the worker doesn't re-hash the staged bytes.
        assert msg["content_hash"] == compute_content_hash(CSV_PROBE)


class TestUploadDedup:
    def test_same_bytes_dedupe_to_existing_table(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        existing = DataTable(
            project_id=project.id,
            display_name="probe",
            pg_table_name=f"data_{project.id.hex[:8]}_probe",
            columns=[{"name": "name", "type": "TEXT"}, {"name": "age", "type": "BIGINT"}],
            row_count=2,
            source_filename="probe.csv",
            status="active",
            content_hash=compute_content_hash(CSV_PROBE),
        )
        db_session.add(existing)
        db_session.commit()

        res = _upload(admin_client, project.id, CSV_PROBE, name="probe")

        assert res.status_code == 202, res.text
        body = res.json()
        assert body["status"] == "deduped"
        assert body["deduped"] is True
        assert body["job_id"] is None
        assert uuid.UUID(body["existing_table_id"]) == existing.id
        # Worker must NOT be enqueued — the whole point of the
        # short-circuit is to avoid re-running the parse + COPY.
        assert stub_dramatiq_send == []

    def test_different_bytes_dont_dedupe(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        existing = DataTable(
            project_id=project.id,
            display_name="probe",
            pg_table_name=f"data_{project.id.hex[:8]}_probe",
            columns=[{"name": "name", "type": "TEXT"}],
            row_count=2,
            source_filename="probe.csv",
            status="active",
            content_hash=compute_content_hash(CSV_PROBE),
        )
        db_session.add(existing)
        db_session.commit()

        res = _upload(admin_client, project.id, CSV_OTHER, name="other")

        assert res.status_code == 202, res.text
        body = res.json()
        assert body["status"] == "pending"
        assert body["deduped"] is False
        # Real enqueue happened — the bytes are new content.
        assert len(stub_dramatiq_send) == 1


class TestCreateTableFromDataFrameDedup:
    def test_repairs_existing_metadata_only_match(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        seed = compute_content_hash(CSV_PROBE)
        existing = DataTable(
            project_id=project.id,
            display_name="seed",
            pg_table_name=f"data_{project.id.hex[:8]}_seed",
            columns=[],
            row_count=0,
            source_filename="seed.csv",
            status="active",
            content_hash=seed,
        )
        db_session.add(existing)
        db_session.commit()

        df = pd.DataFrame({"x": [1, 2, 3]})
        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())

        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="seed",
            df=df,
            source_filename="seed.csv",
            content_hash=seed,
        )

        assert dt.id == existing.id
        assert dt.row_count == 3
        assert dt.live_transaction_id is not None

    def test_failed_snapshot_does_not_persist_metadata_only_table(
        self,
        db_session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A canonical-write failure must not advertise a readable table."""
        import backend.core.tables.transactions as transactions

        content_hash = compute_content_hash(b"canonical write failure")

        def fail_snapshot(*args, **kwargs):
            raise RuntimeError("object storage rejected write")

        monkeypatch.setattr(transactions, "commit_snapshot", fail_snapshot)

        with pytest.raises(RuntimeError, match="object storage rejected write"):
            create_table_from_dataframe(
                session=db_session,
                project_id=project.id,
                display_name="must-not-exist",
                df=pd.DataFrame({"x": [1, 2, 3]}),
                source_filename="failed.csv",
                content_hash=content_hash,
            )

        assert find_datatable_by_content_hash(db_session, project.id, content_hash) is None

    def test_persists_content_hash_on_new_row(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        h = compute_content_hash(CSV_OTHER)
        df = pd.DataFrame({"x": [1, 2, 3]})
        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())

        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="fresh",
            df=df,
            source_filename="fresh.csv",
            content_hash=h,
        )

        assert dt.content_hash == h
        # And the find_by helper resolves it for the next request.
        again = find_datatable_by_content_hash(db_session, project.id, h)
        assert again is not None and again.id == dt.id

    def test_integrity_error_resolves_to_winning_row(
        self,
        db_session: Session,
        project: Project,
        monkeypatch,
    ) -> None:
        """Two parallel ingests of the same bytes both pass the
        pre-enqueue dedup probe, both reach the INSERT, and the
        partial unique index lets only one win. The race-loser must
        not surface as a hard failure — it should resolve to the
        winning row instead."""
        h = compute_content_hash(CSV_OTHER)

        winner = DataTable(
            project_id=project.id,
            display_name="winner",
            pg_table_name=f"data_{project.id.hex[:8]}_winner",
            columns=[],
            row_count=0,
            source_filename="other.csv",
            status="active",
            content_hash=h,
        )
        db_session.add(winner)
        db_session.commit()

        df = pd.DataFrame({"x": [1, 2]})
        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())

        # Force the function past the pre-commit dedup short-circuit
        # so it reaches the INSERT — that's the only way to exercise
        # the IntegrityError handler. We patch find_datatable_by_content_hash
        # to return None on the first call (pre-COPY check) and the
        # winner on the post-IntegrityError re-query.
        import backend.core.tables.ingestion.core as ingest_module

        real_find = ingest_module.find_datatable_by_content_hash
        calls = {"n": 0}

        def _fake_find(session, project_id, content_hash):
            calls["n"] += 1
            if calls["n"] == 1:
                return None
            return real_find(session, project_id, content_hash)

        monkeypatch.setattr(ingest_module, "find_datatable_by_content_hash", _fake_find)

        result = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="loser",
            df=df,
            source_filename="other.csv",
            content_hash=h,
        )

        # The race-loser path returned the winner — not a new row,
        # not an exception.
        assert result.id == winner.id


class TestCopyHappyPath:
    def test_dataframe_round_trips_via_parquet_transaction(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """After the parquet-projection swap: ingest writes a parquet transaction
        (no per-asset Postgres projection). Verify the rows
        round-trip via the DuckDB read tier instead of via SQL
        against pg_table_name."""
        from backend.core.tables.duckdb import read_datatable_rows

        df = pd.DataFrame(
            {
                "id": [1, 2, 3, 4, 5],
                "name": ["a", "b", "c", "d", "e"],
                "score": [0.1, 0.2, 0.3, 0.4, 0.5],
            }
        )
        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())

        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="copy_smoke",
            df=df,
            source_filename="smoke.csv",
        )

        assert dt.row_count == 5
        assert dt.live_transaction_id is not None
        result = read_datatable_rows(db_session, dt)
        assert len(result.rows) == 5
        scores = sorted(r["score"] for r in result.rows)
        assert scores == [0.1, 0.2, 0.3, 0.4, 0.5]


class TestChunkedAppendUpload:
    """The chunked-append path: extracts larger than the per-file bound
    land as an initial upload plus N appends to the same DataTable."""

    def _make_table(self, db_session: Session, project: Project) -> DataTable:
        df = pd.DataFrame({"name": ["alice", "bob"], "age": [30, 25]})
        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())
        return create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="chunked",
            df=df,
            source_filename="chunk1.csv",
            content_hash=compute_content_hash(CSV_PROBE),
        )

    def test_append_upload_enqueues_with_target(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        dt = self._make_table(db_session, project)
        res = admin_client.post(
            "/api/tables/upload",
            files={"file": ("chunk2.csv", io.BytesIO(CSV_OTHER), "text/csv")},
            data={
                "project_id": str(project.id),
                "display_name": "chunked",
                "append_to_table_id": str(dt.id),
            },
        )
        assert res.status_code == 202, res.text
        assert res.json()["deduped"] is False
        assert stub_dramatiq_send[-1]["append_to_table_id"] == str(dt.id)

    def test_append_skips_project_level_dedup(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        # CSV_PROBE's hash is already registered on the seed table; a
        # standalone upload of the same bytes would short-circuit as
        # deduped. The append path must enqueue anyway (append
        # idempotency is per-table, inside commit_append).
        dt = self._make_table(db_session, project)
        res = admin_client.post(
            "/api/tables/upload",
            files={"file": ("chunk2.csv", io.BytesIO(CSV_PROBE), "text/csv")},
            data={
                "project_id": str(project.id),
                "display_name": "chunked",
                "append_to_table_id": str(dt.id),
            },
        )
        assert res.status_code == 202, res.text
        assert res.json()["deduped"] is False
        assert len(stub_dramatiq_send) == 1

    def test_append_unknown_target_404s(
        self,
        admin_client: TestClient,
        async_redis,
        db_session: Session,
        project: Project,
        redis_client,
        stub_dramatiq_send,
    ) -> None:
        res = admin_client.post(
            "/api/tables/upload",
            files={"file": ("chunk.csv", io.BytesIO(CSV_OTHER), "text/csv")},
            data={
                "project_id": str(project.id),
                "display_name": "chunked",
                "append_to_table_id": str(uuid.uuid4()),
            },
        )
        assert res.status_code == 404, res.text
        assert stub_dramatiq_send == []


class TestAppendTableFromDataframe:
    """Core append semantics: schema contract, growth, idempotency."""

    def _seed(self, db_session: Session, project: Project) -> DataTable:
        df = pd.DataFrame({"name": ["alice", "bob"], "age": [30, 25]})
        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())
        return create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="growing",
            df=df,
            source_filename="part1.csv",
        )

    def test_append_grows_row_count_and_preserves_schema(
        self, db_session: Session, project: Project
    ) -> None:
        from backend.core.tables.duckdb import read_datatable_rows
        dt = self._seed(db_session, project)
        before_cols = [c["name"] for c in dt.columns]

        df2 = pd.DataFrame({"name": ["carol"], "age": [41]})
        df2.columns = sanitize_and_deduplicate_columns(df2.columns.tolist())
        dt = append_table_from_dataframe(
            session=db_session,
            datatable_id=dt.id,
            project_id=project.id,
            df=df2,
            source_filename="part2.csv",
            content_hash="chunk2-hash",
        )
        assert dt.row_count == 3
        assert [c["name"] for c in dt.columns] == before_cols
        rows = read_datatable_rows(db_session, dt).rows
        assert sorted(r["name"] for r in rows) == ["alice", "bob", "carol"]

    def test_append_is_idempotent_per_chunk_hash(
        self, db_session: Session, project: Project
    ) -> None:
        dt = self._seed(db_session, project)
        df2 = pd.DataFrame({"name": ["carol"], "age": [41]})
        df2.columns = sanitize_and_deduplicate_columns(df2.columns.tolist())
        for _ in range(2):
            dt = append_table_from_dataframe(
                session=db_session,
                datatable_id=dt.id,
                project_id=project.id,
                df=df2,
                source_filename="part2.csv",
                content_hash="same-chunk-hash",
            )
        assert dt.row_count == 3  # second send deduped inside commit_append

    def test_append_schema_mismatch_raises(
        self, db_session: Session, project: Project
    ) -> None:
        dt = self._seed(db_session, project)
        bad = pd.DataFrame({"name": ["dan"], "height": [180]})
        bad.columns = sanitize_and_deduplicate_columns(bad.columns.tolist())
        with pytest.raises(ValueError, match="append schema mismatch"):
            append_table_from_dataframe(
                session=db_session,
                datatable_id=dt.id,
                project_id=project.id,
                df=bad,
                source_filename="bad.csv",
                content_hash="bad-hash",
            )

    def test_append_to_archived_table_raises(
        self, db_session: Session, project: Project
    ) -> None:
        from datetime import datetime, timezone

        dt = self._seed(db_session, project)
        dt.archived_at = datetime.now(timezone.utc)
        db_session.add(dt)
        db_session.commit()
        df2 = pd.DataFrame({"name": ["eve"], "age": [22]})
        df2.columns = sanitize_and_deduplicate_columns(df2.columns.tolist())
        with pytest.raises(ValueError, match="archived"):
            append_table_from_dataframe(
                session=db_session,
                datatable_id=dt.id,
                project_id=project.id,
                df=df2,
                source_filename="late.csv",
                content_hash="late-hash",
            )

    def test_append_cross_project_raises(
        self, db_session: Session, project: Project
    ) -> None:
        dt = self._seed(db_session, project)
        df2 = pd.DataFrame({"name": ["mallory"], "age": [99]})
        df2.columns = sanitize_and_deduplicate_columns(df2.columns.tolist())
        with pytest.raises(ValueError, match="different project"):
            append_table_from_dataframe(
                session=db_session,
                datatable_id=dt.id,
                project_id=uuid.uuid4(),
                df=df2,
                source_filename="cross.csv",
                content_hash="cross-hash",
            )

    def test_append_clears_table_content_hash(
        self, db_session: Session, project: Project
    ) -> None:
        # After an append the table matches no single source file, so
        # it must leave the project-level dedup index — otherwise a
        # standalone re-upload of chunk 1's bytes would dedup to a
        # table containing more rows than the caller's file.
        df = pd.DataFrame({"name": ["alice"], "age": [30]})
        df.columns = sanitize_and_deduplicate_columns(df.columns.tolist())
        chunk1_hash = compute_content_hash(CSV_PROBE)
        dt = create_table_from_dataframe(
            session=db_session,
            project_id=project.id,
            display_name="hashy",
            df=df,
            source_filename="part1.csv",
            content_hash=chunk1_hash,
        )
        assert dt.content_hash == chunk1_hash
        df2 = pd.DataFrame({"name": ["bob"], "age": [25]})
        df2.columns = sanitize_and_deduplicate_columns(df2.columns.tolist())
        dt = append_table_from_dataframe(
            session=db_session,
            datatable_id=dt.id,
            project_id=project.id,
            df=df2,
            source_filename="part2.csv",
            content_hash="part2-hash",
        )
        assert dt.content_hash is None
        assert find_datatable_by_content_hash(db_session, project.id, chunk1_hash) is None
