from __future__ import annotations

import asyncio
import uuid
from types import SimpleNamespace

from backend.workers.documents.upload_processing import run_bulk_upload, run_document_upload


class _Session:
    def __init__(self, job):
        self._job = job

    def __enter__(self):
        return self

    def __exit__(self, *_exc_info):
        return False

    def get(self, _model, _id):
        return self._job


def test_run_document_upload_processes_staged_file_and_announces() -> None:
    project_id = uuid.uuid4()
    started_by = uuid.uuid4()
    document_id = uuid.uuid4()
    job = SimpleNamespace(project_id=project_id, started_by=started_by)
    updates: list[dict] = []
    announcements: list[dict] = []
    loop = asyncio.new_event_loop()

    class _Pipeline:
        async def process_file(self, **kwargs):
            assert kwargs["filename"] == "report.pdf"
            assert kwargs["data"] == b"file-bytes"
            assert kwargs["mime_type"] == "application/pdf"
            assert kwargs["project_id"] == project_id
            return SimpleNamespace(
                status="processed",
                asset_kind="document",
                document_id=document_id,
                file_id=None,
                chunk_count=7,
                error=None,
            )

    try:
        run_document_upload(
            str(uuid.uuid4()),
            "staging-key",
            "report.pdf",
            "application/pdf",
            refresh_settings=lambda: None,
            get_session=lambda: _Session(job),
            load_staging=lambda key: b"file-bytes" if key == "staging-key" else b"",
            update_job=lambda _job_id, **kwargs: updates.append(kwargs),
            get_pipeline=lambda: _Pipeline(),
            get_loop=lambda: loop,
            announce_documents_ingested=lambda *args, **kwargs: announcements.append(
                {"args": args, "kwargs": kwargs}
            ),
        )
    finally:
        loop.close()

    assert updates[0]["status"] == "running"
    assert updates[-1]["status"] == "complete"
    assert updates[-1]["processed_files"] == 1
    assert updates[-1]["result_details"] == {
        "asset_kind": "document",
        "document_id": str(document_id),
        "file_id": None,
        "chunk_count": 7,
    }
    assert announcements == [
        {
            "args": (project_id,),
            "kwargs": {"started_by": started_by, "document_ids": [document_id]},
        }
    ]


def test_run_bulk_upload_processes_inline_files(monkeypatch) -> None:
    project_id = uuid.uuid4()
    started_by = uuid.uuid4()
    first_document_id = uuid.uuid4()
    second_document_id = uuid.uuid4()
    job = SimpleNamespace(project_id=project_id, started_by=started_by)
    updates: list[dict] = []
    announcements: list[dict] = []
    loop = asyncio.new_event_loop()

    class _Pipeline:
        async def process_file(self, *, filename, data, mime_type, project_id):
            assert mime_type == "text/plain"
            document_id = first_document_id if filename == "a.txt" else second_document_id
            return SimpleNamespace(
                status="processed",
                asset_kind="document",
                document_id=document_id,
                file_id=None,
                chunk_count=len(data),
                error=None,
            )

    class _PipelineOps:
        start_index = 0

        def __init__(self, session_factory, project_id_arg, operation, *, total_items, job_id):
            assert session_factory().get(None, None) is job
            assert project_id_arg == project_id
            assert operation == "document_ingestion"
            assert total_items == 2
            self.logged_decisions: list[tuple] = []

        def __enter__(self):
            return self

        def __exit__(self, *_exc_info):
            return False

        def log_decision(self, *args, **kwargs):
            self.logged_decisions.append((args, kwargs))

        def log_error(self, *_args, **_kwargs):
            raise AssertionError("unexpected error log")

        def checkpoint(self, _index):
            pass

        def update_progress(self, **_kwargs):
            pass

        def update_metrics(self, metrics):
            assert metrics["files_processed"] == 2
            assert metrics["files_failed"] == 0

    monkeypatch.setattr("backend.core.ops.runner.PipelineOps", _PipelineOps)

    try:
        run_bulk_upload(
            str(uuid.uuid4()),
            [
                {"staging_key": "a", "filename": "a.txt", "mime_type": "text/plain"},
                {"staging_key": "b", "filename": "b.txt", "mime_type": "text/plain"},
            ],
            False,
            refresh_settings=lambda: None,
            get_session=lambda: _Session(job),
            load_staging=lambda key: key.encode(),
            update_job=lambda _job_id, **kwargs: updates.append(kwargs),
            get_pipeline=lambda: _Pipeline(),
            get_loop=lambda: loop,
            announce_documents_ingested=lambda *args, **kwargs: announcements.append(
                {"args": args, "kwargs": kwargs}
            ),
        )
    finally:
        loop.close()

    assert updates[0]["status"] == "running"
    assert updates[-1]["status"] == "complete"
    assert updates[-1]["processed_files"] == 2
    assert updates[-1]["failed_files"] == 0
    assert announcements == [
        {
            "args": (project_id,),
            "kwargs": {
                "started_by": started_by,
                "document_ids": [first_document_id, second_document_id],
            },
        }
    ]
