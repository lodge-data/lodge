"""Session-file actions must reject oversized input before reading it."""

from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path
from unittest.mock import patch

import pytest

from backend.core.agent.run_python import (
    deliver,
    deliver_table,
    inspect_source,
    session_executor,
    verify,
)
from backend.core.agent.run_python.bounded_file import SessionFileReadError, read_bounded_file
from backend.core.agent.run_python.deliverable_plan import _deliverable_sha

pytestmark = pytest.mark.unit


class _NoRead:
    def __init__(self, wrapped):
        self.wrapped = wrapped

    def __enter__(self):
        self.wrapped.__enter__()
        return self

    def __exit__(self, *args):
        return self.wrapped.__exit__(*args)

    def fileno(self):
        return self.wrapped.fileno()

    def read(self, *_args):
        raise AssertionError("oversized file was read")


@pytest.mark.parametrize("action", ["deliver", "table", "inspect", "verify", "convert"])
def test_oversized_file_is_refused_before_read(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, action: str
) -> None:
    workdir = tmp_path / "work"
    (workdir / "outputs").mkdir(parents=True)
    path = workdir / "outputs" / "large.docx"
    with path.open("wb") as target:
        target.truncate(4096)
    monkeypatch.setattr(deliver, "MAX_DELIVER_BYTES", 1024)
    monkeypatch.setattr(deliver_table, "MAX_DELIVER_BYTES", 1024)
    monkeypatch.setattr(session_executor, "MAX_DELIVER_BYTES", 1024)
    monkeypatch.setattr(verify, "MAX_DELIVER_BYTES", 1024)
    monkeypatch.setattr(deliver, "session_workdir", lambda _id: workdir)
    monkeypatch.setattr(deliver_table, "session_workdir", lambda _id: workdir)
    original_open = Path.open

    def no_payload_read(target, *args, **kwargs):
        opened = original_open(target, *args, **kwargs)
        return _NoRead(opened) if target == path else opened

    monkeypatch.setattr(Path, "open", no_payload_read)
    relative = "outputs/large.docx"
    identity = uuid.uuid4()
    if action == "deliver":
        result = deliver.deliver_session_file(
            session_factory=None,
            conversation_id=identity,
            project_id=identity,
            user_id=identity,
            auth_user=None,
            emitter=None,
            tool_input={"path": relative},
        )
    elif action == "table":
        result = deliver_table.deliver_session_table(
            session_factory=None,
            conversation_id=identity,
            project_id=identity,
            user_id=identity,
            auth_user=None,
            tool_input={"path": relative, "display_name": "Table"},
        )
    elif action == "inspect":
        result = inspect_source.inspect_file(workdir, relative)
    elif action == "verify":
        result = verify.verify_document(workdir, relative)
    else:
        result = verify.convert_document(workdir, relative, "pdf")
    assert "exceeds" in result["error"]


def test_file_growing_during_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "growing"
    path.write_bytes(b"abc")
    original_open = Path.open

    class GrowingReader(_NoRead):
        def read(self, size):
            with original_open(path, "ab") as writer:
                writer.write(b"def")
            return self.wrapped.read(size)

    def growing_open(target, *args, **kwargs):
        return GrowingReader(original_open(target, *args, **kwargs))

    monkeypatch.setattr(Path, "open", growing_open)
    with pytest.raises(SessionFileReadError):
        read_bounded_file(path, max_bytes=100)


def test_bounded_read_preserves_exact_contents(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"abcdef")
    assert read_bounded_file(path, max_bytes=6) == b"abcdef"


def test_hash_and_staging_do_not_use_whole_file_reads(tmp_path: Path) -> None:
    outputs = tmp_path / "outputs"
    inputs = tmp_path / "inputs"
    outputs.mkdir()
    inputs.mkdir()
    data = b"example" * 200_000
    (outputs / "document").write_bytes(data)
    (inputs / "document").write_bytes(data)
    with patch.object(Path, "read_bytes", side_effect=AssertionError("whole-file read")):
        assert _deliverable_sha(tmp_path, "document") == hashlib.sha256(data).hexdigest()
        assert session_executor.stage_bytes(tmp_path, "document", data) == "inputs/document"


def test_file_appended_after_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "growing"
    path.write_bytes(b"abc")
    original_open = Path.open

    before = path.stat()

    class AppendingReader(_NoRead):
        def read(self, size):
            result = self.wrapped.read(size)
            with original_open(path, "ab") as writer:
                writer.write(b"d")
            os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
            return result

    monkeypatch.setattr(
        Path, "open", lambda target, *a, **kw: AppendingReader(original_open(target, *a, **kw))
    )
    with pytest.raises(SessionFileReadError):
        read_bounded_file(path, max_bytes=100)


def test_same_size_rewrite_during_read_is_refused(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "changed"
    path.write_bytes(b"abc")
    original_open = Path.open

    class RewritingReader(_NoRead):
        def read(self, size):
            result = self.wrapped.read(size)
            with original_open(path, "wb") as writer:
                writer.write(b"xyz")
            return result

    monkeypatch.setattr(
        Path, "open", lambda target, *a, **kw: RewritingReader(original_open(target, *a, **kw))
    )
    with pytest.raises(SessionFileReadError):
        read_bounded_file(path, max_bytes=100)


def test_changed_read_length_is_refused_even_if_file_size_returns_to_original(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "changed"
    path.write_bytes(b"abc")
    original_open = Path.open

    class ChangingReader(_NoRead):
        def read(self, size):
            return self.wrapped.read(size) + b"d"

    monkeypatch.setattr(
        Path, "open", lambda target, *a, **kw: ChangingReader(original_open(target, *a, **kw))
    )
    with pytest.raises(SessionFileReadError):
        read_bounded_file(path, max_bytes=100)
