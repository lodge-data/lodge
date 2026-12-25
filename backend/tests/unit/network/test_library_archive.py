"""Archive originals remain complete, portable and unpublished on interruption."""

import hashlib
import io
import json
import uuid
import zipfile
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from dataclasses import replace

import pytest

from backend.modules.library.transfers import archive_io, archive_run
from backend.modules.library.transfers.archive_io import ArchiveWriter
from backend.modules.library.transfers.control import PlannedEntry, TransferCancelled
from backend.modules.library.transfers.plan import archive_segment
from backend.modules.object_storage.local import LocalFilesystemBackend


def test_zip_preserves_complete_original_and_json_without_preview_limits(monkeypatch, tmp_path):
    storage = LocalFilesystemBackend(tmp_path)
    original = bytes(range(256)) * 100_000
    storage.put("original", original)
    monkeypatch.setattr(archive_io, "get_object_storage", lambda: storage)
    ticks = []
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        writer = ArchiveWriter(archive, lambda: ticks.append(True))
        writer.blob("Complete.bin", "original")
        writer.rows(
            "records.json", ({"index": index, "text": "完整" * 1000} for index in range(1051))
        )
    with zipfile.ZipFile(io.BytesIO(output.getvalue())) as archive:
        assert archive.read("Complete.bin") == original
        rows = json.loads(archive.read("records.json"))
        assert len(rows) == 1051 and rows[-1] == {"index": 1050, "text": "完整" * 1000}
    assert writer.members[0] == {
        "path": "Complete.bin",
        "bytes": len(original),
        "sha256": hashlib.sha256(original).hexdigest(),
    }
    assert len(ticks) > 1051


@pytest.mark.parametrize("name", ["../CON:bad\\file\x00?.txt", "NUL", "..", "a" * 1000, "文" * 200])
def test_zip_paths_are_portable_and_preserve_original_name_in_manifest(name):
    segment = archive_segment(name, uuid.uuid4())
    assert len(segment.encode()) <= 255
    assert all(char not in segment for char in '/\\<>:"|?*\x00')
    assert not segment.endswith((".", " "))
    assert segment.split(" ", 1)[0] not in {"NUL", "CON"}


class Control:
    def __init__(self, *, cancel=False, succeeds=True):
        self.job_id, self.lease = uuid.uuid4(), uuid.uuid4()
        self.pending = [
            PlannedEntry(0, "file", uuid.uuid4(), None, None, "Full original 文" * 1000, "file")
        ]
        self.cancel, self.succeeds = cancel, succeeds
        self.completed = 0
        self.finished = None

    def restart_archive(self):
        self.completed = 0

    def stage_archive(self, key):
        self.archive_key = key

    def forget_archive(self, key):
        assert key == getattr(self, "archive_key", key)
        self.archive_key = None

    def poll(self, **kwargs):
        if self.cancel and self.completed:
            raise TransferCancelled()

    checkpoint = poll

    def next_entry(self):
        return self.pending.pop(0) if self.pending else None

    def record_export(self, ordinal, evidence):
        assert ordinal == 0 and evidence == {"tuple_ids": []}
        self.completed += 1

    def finish(self, state, **kwargs):
        self.finished = (state, kwargs)
        return self.succeeds


@pytest.mark.parametrize("mode", ["success", "cloud", "cancel", "lease_lost", "upload_failure"])
def test_archive_executor_manifest_and_unpublished_object_cleanup(monkeypatch, tmp_path, mode):
    storage = LocalFilesystemBackend(tmp_path)
    storage.put("source", b"All original bytes" * 10000)
    control = Control(cancel=mode == "cancel", succeeds=mode != "lease_lost")
    original_entry = control.pending[0]
    prefix = archive_run.archive_prefix(control.job_id)
    storage.put(prefix + "old-dead-lease.zip", b"Incomplete")
    monkeypatch.setattr(archive_run, "get_object_storage", lambda: storage)
    monkeypatch.setattr(archive_io, "get_object_storage", lambda: storage)
    monkeypatch.setattr(archive_run, "get_session", lambda: nullcontext(None))
    monkeypatch.setattr(archive_run, "viewer_binding_scope", lambda _: nullcontext(None))
    monkeypatch.setattr(archive_run, "project_admission", lambda *args, **kwargs: None)

    def export(session, project, user, entry, writer):
        writer.blob(entry.relative_path + "/original.bin", "source")
        return {"tuple_ids": []}

    monkeypatch.setattr(archive_run, "export_entry", export)
    if mode == "cloud":
        put = storage.put

        def cloud_put(key, data, **kwargs):
            with ThreadPoolExecutor(max_workers=1) as provider:
                result = provider.submit(put, key, data, **kwargs).result()
            return replace(result, size=-1)

        monkeypatch.setattr(storage, "put", cloud_put)
    if mode == "upload_failure":
        put = storage.put

        def failed_put(key, data, **kwargs):
            put(key, data, **kwargs)
            raise IOError("Storage failed after persisting partial bytes")

        monkeypatch.setattr(storage, "put", failed_put)
    if mode in {"cancel", "upload_failure"}:
        with pytest.raises(TransferCancelled if mode == "cancel" else IOError):
            archive_run.run_archive(uuid.uuid4(), uuid.uuid4(), {"binding": {}}, control)
    else:
        archive_run.run_archive(uuid.uuid4(), uuid.uuid4(), {"binding": {}}, control)
    objects = set(storage.list())
    if mode in {"success", "cloud"}:
        key = control.finished[1]["archive_key"]
        assert objects == {"source", key}
        with zipfile.ZipFile(io.BytesIO(storage.get(key))) as archive:
            assert archive.read("file/original.bin") == storage.get("source")
            manifest = json.loads(archive.read("manifest.json"))
            assert manifest["items"][0]["name"] == original_entry.name
            assert manifest["items"][0]["files"][0]["bytes"] == len(storage.get("source"))
    else:
        assert objects == {"source"}
