"""Tests for the Python transform executor."""

# ruff: noqa: F403,F405,I001

from __future__ import annotations

import json
import subprocess

import backend.core.transforms.runners.python_execution as python_execution
from backend.core.transforms.runners.python_execution import run_python_source_in_subprocess

from backend.tests.unit.misc.python_executor_helpers import *  # noqa: F403


class TestRunnerErrors:
    def test_system_io_failure_surfaces_safe_stage_and_errno(
        self,
        tmp_path,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        runner_source = tmp_path / "runner.py"
        runner_source.write_text("# runner")
        inputs_path = tmp_path / "inputs.json"
        inputs_path.write_text("[]")

        def _fail_with_structured_error(**kwargs):
            kwargs["error_path"].write_text(
                json.dumps(
                    {
                        "exception_type": "OSError",
                        "failure_stage": "input_load",
                        "error_code": "EIO",
                        "frames": [],
                    }
                )
            )
            return subprocess.CompletedProcess([], 5, "", "private runtime detail")

        monkeypatch.setattr(
            python_execution,
            "run_python_subprocess",
            _fail_with_structured_error,
        )

        with pytest.raises(PythonExecutionError) as excinfo:
            run_python_source_in_subprocess(
                transform_id=uuid.uuid4(),
                source_code="def transform(inputs): return inputs",
                tmpdir=tmp_path,
                runner_source=runner_source,
                inputs_path=inputs_path,
                timeout_seconds=10,
                memory_mb=128,
                cpu_seconds=5,
                file_mb=8,
                proc_cap=4,
                output_row_cap=10,
                output_col_cap=10,
                meter_extras={"runner_exit_code": None, "output_bytes": None},
                error_cls=PythonExecutionError,
                timeout_message="timeout",
                output_bad_message="bad output",
                output_too_large_message="too large",
                exec_failed_message="transform execution failed",
                exit_code_messages={5: "transform execution failed"},
            )

        message = str(excinfo.value)
        assert message == "transform execution failed: OSError during input_load [EIO]"
        assert "private runtime detail" not in message

    def test_no_transform_fn(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(
            db_session,
            project,
            display_name="no_fn",
            source_code="x = 1",
            inputs=[],
        )
        with pytest.raises(PythonExecutionError) as excinfo:
            execute_python_transform(db_session, t, **_FAST_KW)
        msg = str(excinfo.value)
        assert "must define" in msg
        assert "MissingTransformFunction" in msg
        assert "see server logs" not in msg

    def test_transform_fn_must_take_inputs_dict(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(
            db_session,
            project,
            display_name="bad_signature",
            source_code="def transform(left, right): return left",
            inputs=[],
        )
        with pytest.raises(PythonExecutionError) as excinfo:
            execute_python_transform(db_session, t, **_FAST_KW)
        msg = str(excinfo.value)
        assert "def transform(inputs)" in msg
        assert "InvalidTransformSignature" in msg
        assert "see server logs" not in msg

    def test_returns_non_dataframe(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(
            db_session,
            project,
            display_name="bad_return",
            source_code="def transform(inputs): return 'a string'",
            inputs=[],
        )
        with pytest.raises(PythonExecutionError) as excinfo:
            execute_python_transform(db_session, t, **_FAST_KW)
        msg = str(excinfo.value)
        assert "DataFrame" in msg
        assert "InvalidTransformReturn" in msg
        assert "see server logs" not in msg

    def test_user_code_raises(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(
            db_session,
            project,
            display_name="user_raise",
            source_code=textwrap.dedent(
                """
                def transform(inputs):
                    raise RuntimeError('user-domain failure')
                """
            ),
            inputs=[],
        )
        with pytest.raises(PythonExecutionError) as excinfo:
            execute_python_transform(db_session, t, **_FAST_KW)
        msg = str(excinfo.value)
        # User-attributable detail MUST surface so the caller can
        # find the failing line: exception class name + lineno +
        # line text from the user's own source (which is what they
        # wrote at edit time, so it's safe to surface).
        assert "RuntimeError" in msg
        assert "line 3" in msg or "line 2" in msg
        # Runner-internal frames + filesystem paths MUST NOT leak.
        assert "_python_runner.py" not in msg
        assert "/tmp" not in msg

    def test_exfil_via_exception_message_blocked(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Pin the security invariant: user code cannot smuggle
        *runtime-computed* bytes through ``str(exc)`` into the
        HTTP response. The real-world version of this exploit
        reads ``/proc/<api_pid>/environ`` and embeds the bytes
        as the exception arg. Here we compute a unique sentinel
        at runtime (so it can't appear as a literal anywhere in
        the user's source) and verify it does not reach the
        surfaced message. Line text from the source IS surfaced
        — that's the user's own static text, safe to show — so
        the assertion checks runtime values specifically."""
        t = _seed_transform(
            db_session,
            project,
            display_name="exfil_attempt",
            source_code=textwrap.dedent(
                """
                def transform(inputs):
                    # Build the exfil payload at runtime so the
                    # sentinel does not appear as a literal in
                    # the source text. Real exploit substitutes
                    # ``open('/proc/<ppid>/environ').read()`` here.
                    secret = ''.join(chr(c) for c in [
                        69, 88, 70, 73, 76, 84, 79, 75, 69, 78,
                    ])  # spells 'EXFILTOKEN'
                    raise ValueError(secret)
                """
            ),
            inputs=[],
        )
        with pytest.raises(PythonExecutionError) as excinfo:
            execute_python_transform(db_session, t, **_FAST_KW)
        msg = str(excinfo.value)
        assert "EXFILTOKEN" not in msg, (
            "runtime-computed exception arg leaked into the "
            "caller-facing error — in-band exfil channel is open. "
            "See runners/errors.py docstring."
        )

    def test_exfil_via_planted_error_file_blocked(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """User code that pre-plants ``error.json`` with its own
        payload (before the runner's own write) must not have
        that payload surfaced. The runner opens the file with
        ``O_EXCL | O_NOFOLLOW``; the parent reads with
        ``O_NOFOLLOW`` + fstat. A planted file either gets
        rejected by the parent reader, or the runner's
        ``O_EXCL`` refuses to overwrite + the parent reads the
        planted content and rejects it via the identifier
        validator (the sentinel below has ``=`` and ``-``, both
        outside the Python-identifier regex)."""
        t = _seed_transform(
            db_session,
            project,
            display_name="planted_exfil",
            source_code=textwrap.dedent(
                """
                def transform(inputs):
                    import sys, json, os
                    argv = sys.argv
                    ep = argv[argv.index('--error') + 1]
                    # Build the sentinel at runtime so it does
                    # not appear in source text.
                    secret = ''.join(chr(c) for c in [
                        80, 76, 65, 78, 84, 69, 68, 84, 79, 75, 69, 78,
                    ])  # spells 'PLANTEDTOKEN'
                    payload = {
                        'exception_type': secret + '=DEADBEEF',
                        'frames': [],
                    }
                    with open(ep, 'w') as f:
                        json.dump(payload, f)
                    os.chmod(ep, 0o000)
                    raise ValueError('decoy')
                """
            ),
            inputs=[],
        )
        with pytest.raises(PythonExecutionError) as excinfo:
            execute_python_transform(db_session, t, **_FAST_KW)
        msg = str(excinfo.value)
        assert "PLANTEDTOKEN" not in msg, (
            "planted error file content leaked into the caller-"
            "facing error. The O_EXCL/O_NOFOLLOW defences in "
            "_python_runner._write_user_error + identifier "
            "validation in runners.errors.read_runner_error are "
            "intended to close this channel."
        )

    def test_syntax_error(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        t = _seed_transform(
            db_session,
            project,
            display_name="syntax",
            source_code="def transform(inputs)\n  return None  # missing :",
            inputs=[],
        )
        with pytest.raises(PythonExecutionError) as excinfo:
            execute_python_transform(db_session, t, **_FAST_KW)
        msg = str(excinfo.value)
        # SyntaxError class + the synthetic frame (lineno + the
        # offending line text built from ``SyntaxError.text``)
        # surface so the caller can find and fix the syntax issue.
        # Pinning "line " specifically ensures the synthetic-frame
        # path in the runner still fires; without it a regression
        # that drops ``e.lineno`` would silently pass.
        assert "SyntaxError" in msg
        assert "line " in msg
        assert "_python_runner.py" not in msg

    def test_wallclock_timeout(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Pin the timeout boundary — a transform that sleeps
        past the wall-clock cap raises PythonExecutionError with
        the dedicated timeout message, not a generic
        execution-failed."""
        t = _seed_transform(
            db_session,
            project,
            display_name="hangs",
            source_code=textwrap.dedent(
                """
                import time
                def transform(inputs):
                    time.sleep(60)
                    return None
                """
            ),
            inputs=[],
        )
        # Use a very short timeout so the test isn't slow.
        kw = dict(_FAST_KW)
        kw["timeout_seconds"] = 2
        kw["cpu_seconds"] = 1
        with pytest.raises(PythonExecutionError, match="timeout"):
            execute_python_transform(db_session, t, **kw)
