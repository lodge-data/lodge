"""Tests for the ``run_python`` session executor and sandbox runner.

Pins:

- ``validate_session_code``: empty source, oversized source, syntax
  errors, disallowed import roots, blocked builtin calls, and relative
  imports are all rejected before a subprocess is spent.
- ``run_session_code`` happy path: code writes ``outputs/``, stdout is
  captured, and created/changed files are diffed and reported.
- Error path: exceptions come back with type, message, and frames that
  point at the user's source lines.
- Working-directory jail: ``open()`` outside the session directory is
  refused at runtime; aliased blocked builtins are refused at runtime
  even when the AST pass cannot see them.
- System data and site-packages are readable but never writable: library
  data files (mimetypes db, python-docx's bundled default.docx) load
  inside the jail while writes to those locations stay refused.
- ``class`` statements work inside the restricted namespace
  (``__build_class__`` must be present).
- stdout is truncated at the cap instead of flooding the transcript.
- Files persist across runs in the same session workdir.
- Wall-clock timeout kills the subprocess and reports a Timeout error.
- ``resolve_session_file`` refuses jail escapes and missing files.
- ``stage_bytes`` sanitizes names, reuses identical content, and
  suffixes same-name-different-content collisions instead of serving
  stale bytes.

Security note: ``eval`` / ``exec`` / ``__import__`` appear below only as
string literals passed INTO the sandbox to assert it refuses them; the
test process never evaluates them itself.
"""

from __future__ import annotations

import os
import uuid
from pathlib import Path

import pytest

import backend.core.agent.run_python.session_executor as executor
from backend.core.agent.run_python.session_executor import (
    ALLOWED_IMPORT_ROOTS,
    MAX_CODE_CHARS,
    list_session_files,
    resolve_session_file,
    run_session_code,
    stage_bytes,
    validate_session_code,
)
from backend.core.agent.run_python.session_storage import branch_session_workdir
from backend.core.ontology.branch_scope import selected_branch_scope

pytestmark = pytest.mark.unit


def test_session_root_honors_absolute_shared_runtime_path(tmp_path, monkeypatch) -> None:
    shared_root = tmp_path / "agent-sessions"
    monkeypatch.setenv(executor.SESSION_ROOT_ENV, str(shared_root))

    assert executor.session_root() == shared_root


def test_session_root_rejects_relative_runtime_path(monkeypatch) -> None:
    monkeypatch.setenv(executor.SESSION_ROOT_ENV, "relative/sessions")

    with pytest.raises(ValueError, match="must be an absolute path"):
        executor.session_root()


def test_shared_session_workdir_is_private_and_persists_files(tmp_path, monkeypatch) -> None:
    shared_root = tmp_path / "agent-sessions"
    monkeypatch.setenv(executor.SESSION_ROOT_ENV, str(shared_root))
    conversation_id = uuid.uuid4()

    first = executor.session_workdir(conversation_id)
    (first / ".tmp").mkdir()
    (first / ".tmp" / "checkpoint.txt").write_text("persisted", encoding="utf-8")
    second = executor.session_workdir(conversation_id)

    assert second == first
    assert (second / ".tmp" / "checkpoint.txt").read_text(encoding="utf-8") == "persisted"
    assert shared_root.stat().st_mode & 0o777 == 0o700
    assert first.parent.stat().st_mode & 0o777 == 0o700


def test_session_workdir_persists_across_project_branch_switches(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(executor.SESSION_ROOT_ENV, str(tmp_path / "sessions"))
    conversation_id = uuid.uuid4()
    branch_id = uuid.uuid4()

    main = executor.session_workdir(conversation_id)
    (main / "outputs" / "before-checkout.txt").write_text("durable", encoding="utf-8")
    with selected_branch_scope(branch_id):
        selected = executor.session_workdir(conversation_id)
        (selected / "outputs" / "after-checkout.txt").write_text("shared", encoding="utf-8")
    restored_main = executor.session_workdir(conversation_id)

    assert main == tmp_path / "sessions" / str(conversation_id) / "work"
    assert selected == branch_session_workdir(conversation_id, str(branch_id))
    assert selected == main == restored_main
    assert (selected / "outputs" / "before-checkout.txt").read_text() == "durable"
    assert (restored_main / "outputs" / "after-checkout.txt").read_text() == "shared"


def test_session_workdir_adopts_legacy_branch_files_without_stranding_them(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "sessions"
    monkeypatch.setenv(executor.SESSION_ROOT_ENV, str(root))
    conversation_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    legacy = root / str(conversation_id) / "shell-branches" / str(branch_id) / "work"
    (legacy / "outputs").mkdir(parents=True)
    (legacy / "outputs" / "result.csv").write_text("id\n1\n", encoding="utf-8")

    with selected_branch_scope(branch_id):
        workdir = executor.session_workdir(conversation_id)

    assert (workdir / "outputs" / "result.csv").read_text() == "id\n1\n"
    assert legacy.is_symlink()
    assert legacy.resolve() == workdir.resolve()


def test_legacy_branch_migration_does_not_overwrite_newer_conversation_files(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "sessions"
    monkeypatch.setenv(executor.SESSION_ROOT_ENV, str(root))
    conversation_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    session_dir = root / str(conversation_id)
    current = session_dir / "work" / "outputs" / "result.csv"
    legacy = session_dir / "shell-branches" / str(branch_id) / "work" / "outputs" / "result.csv"
    current.parent.mkdir(parents=True)
    legacy.parent.mkdir(parents=True)
    legacy.write_text("old\n", encoding="utf-8")
    current.write_text("new\n", encoding="utf-8")
    os.utime(legacy, ns=(1, 1))
    os.utime(current, ns=(2, 2))

    workdir = branch_session_workdir(conversation_id, str(branch_id))

    assert (workdir / "outputs" / "result.csv").read_text() == "new\n"


def test_branch_session_workdir_rejects_path_like_namespaces(tmp_path, monkeypatch) -> None:
    monkeypatch.setenv(executor.SESSION_ROOT_ENV, str(tmp_path / "sessions"))

    with pytest.raises(ValueError, match="invalid project branch namespace"):
        branch_session_workdir(uuid.uuid4(), "../../other-conversation")


def test_branch_session_workdir_rejects_a_symlinked_legacy_root(tmp_path, monkeypatch) -> None:
    root = tmp_path / "sessions"
    monkeypatch.setenv(executor.SESSION_ROOT_ENV, str(root))
    conversation_id = uuid.uuid4()
    session_dir = root / str(conversation_id)
    outside = tmp_path / "outside"
    outside.mkdir()
    session_dir.mkdir(parents=True)
    (session_dir / "shell-branches").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="invalid legacy shell workspace root"):
        branch_session_workdir(conversation_id, str(uuid.uuid4()))

    assert list(outside.iterdir()) == []


def test_branch_session_workdir_rejects_a_legacy_alias_outside_the_conversation(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "sessions"
    monkeypatch.setenv(executor.SESSION_ROOT_ENV, str(root))
    conversation_id = uuid.uuid4()
    branch_id = uuid.uuid4()
    branch_dir = root / str(conversation_id) / "shell-branches" / str(branch_id)
    outside = tmp_path / "outside"
    outside.mkdir()
    branch_dir.mkdir(parents=True)
    (branch_dir / "work").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="invalid legacy shell workspace alias"):
        branch_session_workdir(conversation_id, str(branch_id))


def test_session_workdir_rejects_a_workspace_alias_outside_the_conversation(
    tmp_path, monkeypatch
) -> None:
    root = tmp_path / "sessions"
    monkeypatch.setenv(executor.SESSION_ROOT_ENV, str(root))
    conversation_id = uuid.uuid4()
    session_dir = root / str(conversation_id)
    outside = tmp_path / "outside"
    outside.mkdir()
    session_dir.mkdir(parents=True)
    (session_dir / "work").symlink_to(outside, target_is_directory=True)

    with pytest.raises(ValueError, match="invalid conversation workspace"):
        executor.session_workdir(conversation_id)


@pytest.fixture
def workdir(tmp_path: Path) -> Path:
    work = tmp_path / "session" / "work"
    (work / "inputs").mkdir(parents=True)
    (work / "outputs").mkdir(parents=True)
    return work


class TestValidateSessionCode:
    def test_rejects_empty_source(self) -> None:
        with pytest.raises(ValueError, match="code is required"):
            validate_session_code("   \n  ")

    def test_rejects_oversized_source(self) -> None:
        with pytest.raises(ValueError, match="character limit"):
            validate_session_code("x = 1\n" * (MAX_CODE_CHARS // 6 + 1))

    def test_rejects_syntax_error_with_line(self) -> None:
        with pytest.raises(ValueError, match="syntax error at line 2"):
            validate_session_code("x = 1\ndef broken(:\n")

    def test_rejects_disallowed_import_roots(self) -> None:
        with pytest.raises(ValueError, match="imports not allowed"):
            validate_session_code("import socket\n")
        with pytest.raises(ValueError, match="imports not allowed"):
            validate_session_code("from os import path\n")

    def test_rejects_blocked_builtin_calls(self) -> None:
        for snippet in ("eval('1')", "exec('x=1')", "__import__('json')"):
            with pytest.raises(ValueError, match="not allowed"):
                validate_session_code(snippet)

    def test_rejects_relative_imports(self) -> None:
        with pytest.raises(ValueError, match="imports not allowed"):
            validate_session_code("from . import sibling\n")

    def test_accepts_approved_packages_and_stdlib(self) -> None:
        validate_session_code(
            "import json\nimport csv\nimport zipfile\n"
            "from datetime import date\n\nprint(json.dumps({'ok': True}))\n"
        )

    def test_allowlist_covers_artifact_packages(self) -> None:
        for root in ("pandas", "numpy", "openpyxl", "docx", "pypdf", "PIL"):
            assert root in ALLOWED_IMPORT_ROOTS


class TestRunSessionCode:
    def test_writes_output_and_reports_created_files(self, workdir: Path) -> None:
        result = run_session_code(
            workdir,
            "with open('outputs/hello.txt', 'w') as f:\n"
            "    f.write('hi there')\n"
            "print('done writing')\n",
        )
        assert result.ok
        assert "done writing" in result.stdout
        assert result.error is None
        created = [f["path"] for f in result.files_created]
        assert "outputs/hello.txt" in created
        assert (workdir / "outputs" / "hello.txt").read_text() == "hi there"

    def test_error_reports_user_source_frames(self, workdir: Path) -> None:
        result = run_session_code(
            workdir,
            "x = 1\nraise ValueError('boom on line two')\n",
        )
        assert not result.ok
        assert result.error is not None
        assert result.error["type"] == "ValueError"
        assert "boom on line two" in result.error["message"]
        assert any(frame["lineno"] == 2 for frame in result.error["frames"])

    def test_open_outside_workdir_is_refused(self, workdir: Path) -> None:
        outside = workdir.parent.parent / "secret.txt"
        outside.write_text("private")
        result = run_session_code(workdir, f"open({str(outside)!r}).read()\n")
        assert not result.ok
        assert result.error is not None
        assert result.error["type"] == "PermissionError"

    def test_relative_escape_is_refused(self, workdir: Path) -> None:
        result = run_session_code(workdir, "open('../escape.txt', 'w').write('out')\n")
        assert not result.ok
        assert result.error is not None
        assert result.error["type"] == "PermissionError"
        assert not (workdir.parent / "escape.txt").exists()

    def test_aliased_blocked_builtin_refused_at_runtime(self, workdir: Path) -> None:
        # The AST pass only sees direct calls; the runtime table must
        # still refuse an aliased lookup.
        result = run_session_code(workdir, "f = eval\nf('1 + 1')\n")
        assert not result.ok
        assert result.error is not None
        assert "eval is not allowed" in result.error["message"]

    def test_class_statements_work(self, workdir: Path) -> None:
        result = run_session_code(
            workdir,
            "class Row:\n"
            "    def __init__(self, value):\n"
            "        self.value = value\n"
            "print(Row(41).value + 1)\n",
        )
        assert result.ok, result.error
        assert "42" in result.stdout

    def test_stdout_truncated_at_cap(self, workdir: Path, monkeypatch) -> None:
        monkeypatch.setattr(executor, "STDOUT_CAP_CHARS", 100)
        result = run_session_code(workdir, "print('x' * 10_000)\n")
        assert result.ok
        assert result.stdout_truncated
        assert len(result.stdout) <= 100

    def test_files_persist_across_runs(self, workdir: Path) -> None:
        first = run_session_code(
            workdir,
            "with open('outputs/state.txt', 'w') as f:\n    f.write('round one')\n",
        )
        assert first.ok
        second = run_session_code(
            workdir,
            "print(open('outputs/state.txt').read())\n",
        )
        assert second.ok
        assert "round one" in second.stdout
        # Second run did not re-create the file.
        assert "outputs/state.txt" not in [f["path"] for f in second.files_created]

    def test_wall_clock_timeout_reported(self, workdir: Path, monkeypatch) -> None:
        monkeypatch.setattr(executor, "WALL_CLOCK_SECONDS", 2)
        result = run_session_code(workdir, "while True:\n    pass\n")
        assert not result.ok
        assert result.error is not None
        assert result.error["type"] == "Timeout"

    def test_pandas_excel_roundtrip_works_in_jail(self, workdir: Path) -> None:
        # Regression: pandas.to_excel -> openpyxl -> mimetypes lazily reads
        # system files like /etc/apache2/mime.types; the jail must allow
        # those read-only system-data opens or every Excel write fails.
        result = run_session_code(
            workdir,
            "import pandas as pd\n"
            "df = pd.DataFrame({'n': [1, 2, 3], 'sq': [1, 4, 9]})\n"
            "df.to_excel('outputs/squares.xlsx', sheet_name='Squares', index=False)\n"
            "back = pd.read_excel('outputs/squares.xlsx', sheet_name='Squares')\n"
            "assert back.equals(df), 'roundtrip mismatch'\n"
            "print('excel roundtrip ok')\n",
        )
        assert result.ok, result.error
        assert "excel roundtrip ok" in result.stdout
        created = [f["path"] for f in result.files_created]
        assert "outputs/squares.xlsx" in created
        # Library scratch files under .tmp stay invisible to file listings.
        assert not [path for path in created if path.startswith(".tmp")]

    def test_system_files_still_blocked_for_writes(self, workdir: Path) -> None:
        result = run_session_code(workdir, "open('/usr/share/zoneinfo/UTC', 'r+b')\n")
        assert not result.ok
        assert result.error is not None
        assert result.error["type"] in {"PermissionError", "OSError"}

    def test_bare_docx_document_works_in_jail(self, workdir: Path) -> None:
        # Regression: bare Document() reads python-docx's bundled default.docx
        # from site-packages; the jail used to refuse that read, and
        # python-docx masks the PermissionError as a misleading
        # PackageNotFoundError. Site-packages must be readable in-jail.
        result = run_session_code(
            workdir,
            "from docx import Document\n"
            "doc = Document()\n"
            "doc.add_paragraph('hello from the jail')\n"
            "doc.save('outputs/note.docx')\n"
            "check = Document('outputs/note.docx')\n"
            "assert check.paragraphs[-1].text == 'hello from the jail'\n"
            "print('bare document ok')\n",
        )
        assert result.ok, result.error
        assert "bare document ok" in result.stdout
        assert "outputs/note.docx" in [f["path"] for f in result.files_created]

    def test_site_packages_still_blocked_for_writes(self, workdir: Path) -> None:
        # Site-packages reads are allowed (bundled library data); any write
        # mode must still be refused by the jail's mode check.
        result = run_session_code(
            workdir,
            "import docx\nopen(docx.__file__, 'a')\n",
        )
        assert not result.ok
        assert result.error is not None
        assert result.error["type"] == "PermissionError"

    def test_disallowed_import_refused_at_runtime(self, workdir: Path) -> None:
        # Belt-and-suspenders: even if code sneaks past static checks,
        # the child process import hook refuses non-allowlisted roots.
        result = run_session_code(workdir, "importer = __import__\nimporter('socket')\n")
        assert not result.ok
        assert result.error is not None


class TestSessionFiles:
    def test_list_session_files(self, workdir: Path) -> None:
        (workdir / "inputs" / "data.csv").write_text("a,b\n1,2\n")
        files = list_session_files(workdir)
        assert {"path": "inputs/data.csv", "size_bytes": 8} in files

    def test_resolve_refuses_escape(self, workdir: Path) -> None:
        (workdir.parent / "outside.txt").write_text("nope")
        with pytest.raises(ValueError, match="outside the session"):
            resolve_session_file(workdir, "../outside.txt")

    def test_resolve_refuses_missing_and_empty(self, workdir: Path) -> None:
        with pytest.raises(ValueError, match="no such session file"):
            resolve_session_file(workdir, "outputs/missing.txt")
        with pytest.raises(ValueError, match="path is required"):
            resolve_session_file(workdir, "  ")

    def test_resolve_happy_path(self, workdir: Path) -> None:
        target = workdir / "outputs" / "report.txt"
        target.write_text("finished")
        assert resolve_session_file(workdir, "outputs/report.txt") == target.resolve()


class TestStageBytes:
    def test_sanitizes_directory_components(self, workdir: Path) -> None:
        rel = stage_bytes(workdir, "../../etc/passwd", b"data")
        assert rel == "inputs/passwd"
        assert (workdir / "inputs" / "passwd").read_bytes() == b"data"

    def test_identical_content_is_reused(self, workdir: Path) -> None:
        first = stage_bytes(workdir, "report.csv", b"a,b\n1,2\n")
        second = stage_bytes(workdir, "report.csv", b"a,b\n1,2\n")
        assert first == second == "inputs/report.csv"

    def test_same_name_different_content_gets_suffix(self, workdir: Path) -> None:
        first = stage_bytes(workdir, "report.csv", b"a,b\n1,2\n")
        # Same byte length, different content — must not serve stale bytes.
        second = stage_bytes(workdir, "report.csv", b"a,b\n9,8\n")
        assert first == "inputs/report.csv"
        assert second == "inputs/report_2.csv"
        assert (workdir / "inputs" / "report_2.csv").read_bytes() == b"a,b\n9,8\n"
