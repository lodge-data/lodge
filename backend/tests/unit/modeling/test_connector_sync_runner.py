from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

from backend.core.connectors.runtime import SyncResult
from backend.workers.connectors.sync_actor import reconcile_source_progress
from backend.workers.connectors.sync_runner import (
    processed_file_count,
    record_progress_update_due,
    run_connector_sync_streams,
)


def test_record_progress_is_time_bounded_while_total_tracks_discovery() -> None:
    assert record_progress_update_due(
        done=1,
        expected_total=50_000,
        last_done=-1,
        now=1.0,
        last_updated_at=0.0,
        min_seconds=2.0,
    )
    assert not record_progress_update_due(
        done=2,
        expected_total=50_000,
        last_done=1,
        now=2.9,
        last_updated_at=1.0,
        min_seconds=2.0,
    )
    assert record_progress_update_due(
        done=50_000,
        expected_total=50_000,
        last_done=1,
        now=1.1,
        last_updated_at=1.0,
        min_seconds=2.0,
    )


def test_record_progress_streaming_total_never_forces_per_row_writes() -> None:
    # A streaming source has no expected total, so its running total equals
    # ``done`` on every row. Without an expected total the final-row arm must
    # not fire, or every row persists three database writes and the sync runs
    # at database round-trip speed.
    assert not record_progress_update_due(
        done=52_287,
        expected_total=None,
        last_done=52_286,
        now=1.1,
        last_updated_at=1.0,
        min_seconds=2.0,
    )
    # The time bound still emits.
    assert record_progress_update_due(
        done=52_288,
        expected_total=None,
        last_done=52_000,
        now=3.5,
        last_updated_at=1.0,
        min_seconds=2.0,
    )
    # The first row still emits so the phase becomes visible immediately.
    assert record_progress_update_due(
        done=1,
        expected_total=None,
        last_done=-1,
        now=1.0,
        last_updated_at=0.0,
        min_seconds=2.0,
    )


def test_replayed_snapshot_source_resets_abandoned_attempt_progress() -> None:
    updates: list[dict] = []

    counts = reconcile_source_progress(
        source=SimpleNamespace(RESTARTS_FROM_BEGINNING=True),
        job_id=uuid.uuid4(),
        prior_counts=(2_526, 0, 2, 2_528),
        update_job=lambda _job_id, **kwargs: updates.append(kwargs),
    )

    assert counts == (0, 0, 0, 0)
    assert updates == [
        {
            "total_files": 0,
            "processed_files": 0,
            "skipped_files": 0,
            "failed_files": 0,
        }
    ]


def test_resumable_source_keeps_durable_progress() -> None:
    updates: list[dict] = []

    counts = reconcile_source_progress(
        source=SimpleNamespace(RESTARTS_FROM_BEGINNING=False),
        job_id=uuid.uuid4(),
        prior_counts=(200, 3, 1, 204),
        update_job=lambda _job_id, **kwargs: updates.append(kwargs),
    )

    assert counts == (200, 3, 1, 204)
    assert updates == []


def test_source_reconciles_progress_to_its_durable_boundary() -> None:
    updates: list[dict] = []

    counts = reconcile_source_progress(
        source=SimpleNamespace(
            reconcile_replayed_progress=lambda _prior: (96, 0, 4, 100),
        ),
        job_id=uuid.uuid4(),
        prior_counts=(125, 0, 5, 130),
        update_job=lambda _job_id, **kwargs: updates.append(kwargs),
    )

    assert counts == (96, 0, 4, 100)
    assert updates == [
        {
            "total_files": 100,
            "processed_files": 96,
            "skipped_files": 0,
            "failed_files": 4,
        }
    ]


def test_connector_sync_persists_active_page_progress(monkeypatch) -> None:
    import backend.core.connectors.runtime as runtime

    class _Reader:
        def __init__(self, **kwargs):
            self.on_extraction_progress = kwargs["on_extraction_progress"]

        async def read_stream(self, stream, pipeline_ops_factory):
            del stream, pipeline_ops_factory
            result = SyncResult(files_found=1)
            self.on_extraction_progress(
                "large-scan.pdf",
                {
                    "page_number": 17,
                    "page_count": 100,
                    "pages_completed": 12,
                    "status": "complete",
                },
                result,
            )
            return result

    monkeypatch.setattr(runtime, "StreamReader", _Reader)
    updates: list[dict] = []
    pipeline_updates: list[dict] = []
    loop = asyncio.new_event_loop()
    try:
        run_connector_sync_streams(
            source=SimpleNamespace(
                finalize_sync=lambda **kwargs: {},
                expected_total_files=lambda: 4_184,
            ),
            connector_snapshot=SimpleNamespace(
                connector_type="azure_blob",
                config_json={},
            ),
            streams=[SimpleNamespace(name="files")],
            pipeline=object(),
            loop=loop,
            session_factory=lambda: None,
            project_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            connector_id=uuid.uuid4(),
            started_by=None,
            dispatch_context=None,
            cumulative_processed_document_ids=set(),
            prior_processed_files=0,
            prior_skipped_files=0,
            prior_failed_files=0,
            prior_total_files=0,
            should_cancel=lambda: False,
            update_job=lambda _job_id, **kwargs: updates.append(kwargs),
            update_pipeline_connector_progress=lambda **kwargs: pipeline_updates.append(kwargs),
            announce_documents_ingested=lambda *args, **kwargs: None,
            listing_progress_update_every_files=250,
            listing_progress_update_min_seconds=2.0,
            pipeline_node_progress_update_min_seconds=2.0,
        )
    finally:
        loop.close()

    extraction_update = next(
        update
        for update in updates
        if update.get("result_details", {}).get("phase") == "extracting_document_pages"
    )
    assert extraction_update["result_details"]["current"] == 12
    assert extraction_update["result_details"]["total"] == 100
    assert extraction_update["total_files"] == 4_184
    assert extraction_update["result_details"]["active_extractions"] == [
        {
            "filename": "large-scan.pdf",
            "pages_completed": 12,
            "page_count": 100,
            "status": "complete",
        }
    ]
    assert pipeline_updates[0]["counts"]["extraction_pages_completed"] == 12


def test_connector_sync_persists_large_file_progress(monkeypatch) -> None:
    import backend.core.connectors.runtime as runtime

    class Reader:
        def __init__(self, **kwargs):
            self.report = kwargs["on_extraction_progress"]

        async def read_stream(self, stream, pipeline_ops_factory):
            del stream, pipeline_ops_factory
            result = SyncResult(files_found=1)
            self.report(
                "game.mov",
                {
                    "kind": "file_transfer",
                    "status": "Downloading source",
                    "bytes_completed": 20,
                    "bytes_total": 100,
                },
                result,
            )
            return result

    monkeypatch.setattr(runtime, "StreamReader", Reader)
    updates, pipeline_updates = [], []
    loop = asyncio.new_event_loop()
    try:
        run_connector_sync_streams(
            source=SimpleNamespace(
                finalize_sync=lambda **_kwargs: {}, expected_total_files=lambda: 1
            ),
            connector_snapshot=SimpleNamespace(connector_type="google_drive", config_json={}),
            streams=[SimpleNamespace(name="files")],
            pipeline=object(),
            loop=loop,
            session_factory=lambda: None,
            project_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            connector_id=uuid.uuid4(),
            started_by=None,
            dispatch_context=None,
            cumulative_processed_document_ids=set(),
            prior_processed_files=0,
            prior_skipped_files=0,
            prior_failed_files=0,
            prior_total_files=0,
            should_cancel=lambda: False,
            update_job=lambda _id, **kwargs: updates.append(kwargs),
            update_pipeline_connector_progress=lambda **kwargs: pipeline_updates.append(kwargs),
            announce_documents_ingested=lambda *_a, **_kw: None,
            listing_progress_update_every_files=250,
            listing_progress_update_min_seconds=2.0,
            pipeline_node_progress_update_min_seconds=2.0,
        )
    finally:
        loop.close()
    update = next(
        u for u in updates if u.get("result_details", {}).get("phase") == "transferring_source_file"
    )
    assert update["result_details"]["current"] == 20
    assert update["result_details"]["total"] == 100
    assert update["result_details"]["active_file_transfer"]["filename"] == "game.mov"
    assert pipeline_updates[0]["phase"] == "transferring_source_file"


def test_tables_and_documents_both_count_as_processed_files() -> None:
    # A Drive folder of 9 spreadsheets and 3 PDFs: the PDFs must not replace the
    # spreadsheet count once the first one finishes.
    documents = {uuid.uuid4() for _ in range(3)}
    assert (
        processed_file_count(
            prior_processed_files=0,
            prior_document_count=0,
            attempt_processed=12,
            attempt_document_ids=3,
            document_ids=documents,
        )
        == 12
    )


def test_counting_stays_monotonic_as_the_first_document_lands() -> None:
    first = uuid.uuid4()
    before = processed_file_count(
        prior_processed_files=0,
        prior_document_count=0,
        attempt_processed=6,
        attempt_document_ids=0,
        document_ids=set(),
    )
    after = processed_file_count(
        prior_processed_files=0,
        prior_document_count=0,
        attempt_processed=7,
        attempt_document_ids=1,
        document_ids={first},
    )
    assert (before, after) == (6, 7)


def test_a_resumed_attempt_counts_a_reprocessed_document_once() -> None:
    # The earlier attempt processed 4 tables and document A. The resumed
    # attempt processes A again, then document B.
    a, b = uuid.uuid4(), uuid.uuid4()
    assert (
        processed_file_count(
            prior_processed_files=5,
            prior_document_count=1,
            attempt_processed=2,
            attempt_document_ids=2,
            document_ids={a, b},
        )
        == 6
    )


def _file_progress_updates(monkeypatch, *, streams: int, listed: bool, expected_total=None):
    """Run the sync with a reader that reports one processed file per stream."""
    source = SimpleNamespace(finalize_sync=lambda **kwargs: {})
    if expected_total is not None:
        source.expected_total_files = lambda: expected_total
    _, job_updates, pipeline_updates = _run_sync(
        monkeypatch, source, streams=streams, listed=listed
    )
    return job_updates, pipeline_updates


def test_names_of_the_chosen_files_read_reach_the_sync_summary(monkeypatch) -> None:
    source = SimpleNamespace(
        finalize_sync=lambda **kwargs: {}, chosen_names={"S3": "SITE WORK LOG.xlsx"}
    )
    run, _, _ = _run_sync(monkeypatch, source, streams=1, listed=True)
    assert run.result_details["chosen_names"] == {"S3": "SITE WORK LOG.xlsx"}


def test_a_sync_that_named_nothing_adds_no_names(monkeypatch) -> None:
    source = SimpleNamespace(finalize_sync=lambda **kwargs: {}, chosen_names={})
    run, _, _ = _run_sync(monkeypatch, source, streams=1, listed=True)
    assert "chosen_names" not in run.result_details


def _run_sync(monkeypatch, source, *, streams: int, listed: bool):
    import backend.core.connectors.runtime as runtime

    class _Reader:
        def __init__(self, **kwargs):
            self.on_file_progress = kwargs["on_file_progress"]

        async def read_stream(self, stream, pipeline_ops_factory):
            del stream, pipeline_ops_factory
            result = SyncResult(files_found=1, processed=1, listing_complete=listed)
            self.on_file_progress(result)
            return result

    monkeypatch.setattr(runtime, "StreamReader", _Reader)
    pipeline_updates: list[dict] = []
    job_updates: list[dict] = []
    loop = asyncio.new_event_loop()
    try:
        run = run_connector_sync_streams(
            source=source,
            connector_snapshot=SimpleNamespace(connector_type="asana", config_json={}),
            streams=[SimpleNamespace(name=f"s{index}") for index in range(streams)],
            pipeline=object(),
            loop=loop,
            session_factory=lambda: None,
            project_id=uuid.uuid4(),
            job_id=uuid.uuid4(),
            connector_id=uuid.uuid4(),
            started_by=None,
            dispatch_context=None,
            cumulative_processed_document_ids=set(),
            prior_processed_files=0,
            prior_skipped_files=0,
            prior_failed_files=0,
            prior_total_files=0,
            should_cancel=lambda: False,
            update_job=lambda _job_id, **kwargs: job_updates.append(kwargs),
            update_pipeline_connector_progress=lambda **kwargs: pipeline_updates.append(kwargs),
            announce_documents_ingested=lambda *args, **kwargs: None,
            listing_progress_update_every_files=250,
            listing_progress_update_min_seconds=2.0,
            pipeline_node_progress_update_min_seconds=0.0,
        )
    finally:
        loop.close()
    return run, job_updates, pipeline_updates


def test_a_source_that_reads_as_it_goes_reports_its_total_as_found_so_far(monkeypatch) -> None:
    jobs, pipeline = _file_progress_updates(monkeypatch, streams=1, listed=False)

    assert [update["counts"]["total_known"] for update in pipeline] == [False]
    assert pipeline[0]["message"] == "Processed 1 item(s) so far"
    assert jobs[0]["result_details"]["total_known"] is False


def test_a_listed_last_stream_reports_a_final_total(monkeypatch) -> None:
    _jobs, pipeline = _file_progress_updates(monkeypatch, streams=1, listed=True)

    assert pipeline[0]["counts"]["total_known"] is True
    assert pipeline[0]["message"] == "Processed 1 of 1 item(s)"


def test_a_listed_stream_with_more_streams_to_read_is_not_final(monkeypatch) -> None:
    _jobs, pipeline = _file_progress_updates(monkeypatch, streams=2, listed=True)

    assert [update["counts"]["total_known"] for update in pipeline] == [False, True]


def test_a_source_that_states_its_total_up_front_is_final(monkeypatch) -> None:
    _jobs, pipeline = _file_progress_updates(
        monkeypatch, streams=1, listed=False, expected_total=40
    )

    assert pipeline[0]["counts"]["total_known"] is True
    assert pipeline[0]["message"] == "Processed 1 of 40 item(s)"
