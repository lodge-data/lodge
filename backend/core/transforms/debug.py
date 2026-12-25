"""Transform debugger.

A ``debug_transform`` call runs the transform's source code against real
data and returns a preview of the output without committing any changes.

SQL transforms:
    The transform is planned exactly as a real run plans it: the same input
    resolution, the same input aliases, the same SELECT-only and project
    namespace checks.  Inputs that a real run reads through DuckDB-on-Parquet
    are read the same way here, the result is capped at 100 rows, and it is
    shaped by the same output-frame step a run writes, without writing it.
    A transform that a real run sends down the legacy Postgres path (no
    Parquet-backed inputs, e.g. ``SELECT 1``) is previewed there with LIMIT
    100 plus ``EXPLAIN (FORMAT TEXT)``.  Either way the work happens inside a
    SAVEPOINT that always rolls back, so no DataTable is created.

Python transforms:
    The sandboxed subprocess runs exactly as in production, but
    ``_materialize_output`` is skipped — no DataTable row is created,
    no DB commit happens.  The first 100 rows from the parquet output
    file + the captured stdout are returned.  The subprocess DOES write
    to a temp parquet file (necessary to see output), but that file lives
    in a ``TemporaryDirectory`` that is cleaned up on return.

"""

from __future__ import annotations

import json
import logging
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import text
from sqlmodel import Session

from backend.models.transforms import Transform, TransformKind

logger = logging.getLogger(__name__)

_DEBUG_PREVIEW_LIMIT = 100


@dataclass
class TransformDebugResult:
    """Outcome of a debug / dry-run execution.

    ``preview_rows`` contains up to 100 serialization-safe dicts.
    ``error`` is non-None when execution failed (caller-safe message,
    no raw psycopg2 / exception internals).
    """

    kind: str
    preview_rows: list[dict[str, Any]] = field(default_factory=list)
    explain_plan: Optional[str] = None
    captured_stdout: Optional[str] = None
    error: Optional[str] = None


def debug_transform(session: Session, transform: Transform) -> TransformDebugResult:
    """Dispatch to the kind-specific debug runner."""
    if transform.kind == TransformKind.SQL.value:
        return _debug_sql(session, transform)
    if transform.kind == TransformKind.PYTHON.value:
        return _debug_python(session, transform)
    return TransformDebugResult(
        kind=transform.kind,
        error=f"Debug is not supported for transform.kind={transform.kind!r}.",
    )


# ---------------------------------------------------------------------------
# SQL debug
# ---------------------------------------------------------------------------


def _debug_sql(session: Session, transform: Transform) -> TransformDebugResult:
    """Plan + preview the SQL inside a SAVEPOINT that always rolls back."""
    from backend.core.transforms.errors import TransformExecutionError

    sp = session.begin_nested()
    try:
        return _debug_sql_planned(session, transform)
    except TransformExecutionError as exc:
        return TransformDebugResult(kind="sql", error=str(exc))
    except Exception:
        logger.exception("SQL debug failed for transform %s", transform.id)
        return TransformDebugResult(kind="sql", error="SQL execution failed; see server logs.")
    finally:
        # Always rollback — debug must never persist any state.
        sp.rollback()


def _debug_sql_planned(session: Session, transform: Transform) -> TransformDebugResult:
    """Read the transform's inputs through the engine a real run would use."""
    from backend.core.transforms.sql.executor import plan_sql_transform, query_sql_plan
    from backend.core.transforms.sql.materialization import _sql_output_frame

    plan = plan_sql_transform(session, transform)
    queried = query_sql_plan(session, transform, plan, max_rows=_DEBUG_PREVIEW_LIMIT)
    if queried is None:
        return _debug_sql_legacy_postgres(session, plan.select_sql)
    arrow_result, _ = queried
    frame, _lineage = _sql_output_frame(arrow_result, transform_id=transform.id)
    # Missing values come back from pandas as NaN/NaT; JSON has only null.
    frame = frame.astype(object).where(frame.notna(), None)
    return TransformDebugResult(kind="sql", preview_rows=_json_safe(frame.to_dict("records")))


def _debug_sql_legacy_postgres(session: Session, select_sql: str) -> TransformDebugResult:
    """Preview a transform a real run would execute as Postgres CREATE TABLE AS."""
    # EXPLAIN — no actual rows executed.
    explain_rows = session.execute(text(f"EXPLAIN (FORMAT TEXT) {select_sql}")).all()
    explain_plan = "\n".join(row[0] for row in explain_rows)

    # Preview: run with LIMIT so we never read the full result set.
    preview_cursor = session.execute(
        text(f"SELECT * FROM ({select_sql}) AS __debug_preview LIMIT :n"),
        {"n": _DEBUG_PREVIEW_LIMIT},
    )
    keys = list(preview_cursor.keys())
    preview_rows = [dict(zip(keys, row)) for row in preview_cursor.all()]
    return TransformDebugResult(
        kind="sql",
        preview_rows=_json_safe(preview_rows),
        explain_plan=explain_plan,
    )


def _json_safe(rows: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Serialize values JSON can't represent natively (UUIDs, datetimes,
    Decimal from numeric columns)."""
    return json.loads(json.dumps(rows, default=str))


# ---------------------------------------------------------------------------
# Python debug
# ---------------------------------------------------------------------------


def _debug_python(session: Session, transform: Transform) -> TransformDebugResult:
    """Run the Python transform in the sandbox; skip materialization."""
    from backend.core.transforms.execution.python import (
        _RUNNER_SOURCE,
        PythonExecutionError,
        _resolve_inputs,
        _run_subprocess,
        _stage_inputs,
    )
    from backend.core.transforms.execution.runner_memory import runner_memory_mb_for_inputs

    _DEFAULT_WALLCLOCK = 30  # shorter timeout for interactive debug
    _DEFAULT_MEMORY_MB = 256
    _DEFAULT_CPU_SECONDS = 15
    _DEFAULT_FILE_MB = 64
    _DEFAULT_PROC_CAP = 8
    _INPUT_ROW_CAP = 10_000

    try:
        resolved = _resolve_inputs(session, transform, row_cap=_INPUT_ROW_CAP)
    except PythonExecutionError as exc:
        return TransformDebugResult(kind="python", error=str(exc))
    except Exception:
        logger.exception("failed to resolve inputs for debug transform %s", transform.id)
        return TransformDebugResult(kind="python", error="Failed to load input tables.")

    with tempfile.TemporaryDirectory(prefix="transform_debug_") as tmp_str:
        tmpdir = Path(tmp_str)
        try:
            staged = _stage_inputs(session, resolved, tmpdir, row_cap=_INPUT_ROW_CAP)
            inputs_path = staged.manifest_path
        except PythonExecutionError as exc:
            # Propagate the caller-facing message directly (e.g. input too large).
            return TransformDebugResult(kind="python", error=str(exc))
        except Exception:
            logger.exception("failed to stage inputs for debug transform %s", transform.id)
            return TransformDebugResult(kind="python", error="Failed to stage input tables.")

        runner_path = tmpdir / "_python_runner.py"
        shutil.copyfile(_RUNNER_SOURCE, runner_path)

        source_path = tmpdir / "source.py"
        source_path.write_text(transform.source_code)
        output_path = tmpdir / "output.parquet"
        error_path = tmpdir / "error.json"

        try:
            completed = _run_subprocess(
                runner_path=runner_path,
                output_path=output_path,
                source_path=source_path,
                inputs_path=inputs_path,
                error_path=error_path,
                timeout_seconds=_DEFAULT_WALLCLOCK,
                memory_mb=runner_memory_mb_for_inputs(
                    staged.uncompressed_bytes, requested_mb=_DEFAULT_MEMORY_MB
                ),
                cpu_seconds=_DEFAULT_CPU_SECONDS,
                file_mb=_DEFAULT_FILE_MB,
                proc_cap=_DEFAULT_PROC_CAP,
            )
        except subprocess.TimeoutExpired:
            return TransformDebugResult(
                kind="python",
                error=f"Debug run exceeded {_DEFAULT_WALLCLOCK}s timeout.",
            )
        except OSError:
            logger.exception("failed to spawn debug runner for transform %s", transform.id)
            return TransformDebugResult(kind="python", error="Failed to start debug runner.")

        captured_stdout = (completed.stdout or "")[:4096]

        if completed.returncode != 0:
            from backend.core.transforms.runners.errors import (
                STRUCTURED_ERROR_EXIT_CODES,
                format_user_error,
                read_runner_error,
            )

            # Map known OS signal exit codes to actionable messages so the
            # user knows the debug sandbox killed their process vs. a code bug.
            _EXIT_MSG = {
                137: "Runner killed (OOM or SIGKILL); try reducing input size.",
                152: "Runner killed (file-size limit). Debug sandbox uses 64 MB output cap.",
            }
            if completed.returncode in _EXIT_MSG:
                exit_msg = _EXIT_MSG[completed.returncode]
            elif completed.returncode in STRUCTURED_ERROR_EXIT_CODES:
                # User failures include source frames; runner I/O failures
                # include only safe exception type, stage, and errno.
                detail = read_runner_error(error_path)
                base = f"Python runner exited with code {completed.returncode}"
                exit_msg = format_user_error(base, detail)
            else:
                exit_msg = (
                    f"Python runner exited with code {completed.returncode}; see captured output."
                )
            return TransformDebugResult(
                kind="python",
                captured_stdout=captured_stdout,
                error=exit_msg,
            )

        if not output_path.exists():
            return TransformDebugResult(
                kind="python",
                captured_stdout=captured_stdout,
                error="Runner produced no output file.",
            )

        # Read preview rows from the parquet — still inside the tmpdir.
        try:
            import pyarrow.parquet as pq  # lazy import — optional dep

            table = pq.read_table(output_path)
            preview = table.slice(0, _DEBUG_PREVIEW_LIMIT).to_pydict()
            row_count = table.num_rows
            keys = list(preview.keys())
            preview_rows = [
                {k: preview[k][i] for k in keys}
                for i in range(min(row_count, _DEBUG_PREVIEW_LIMIT))
            ]
            safe_rows = _json_safe(preview_rows)
        except Exception:
            logger.exception("failed to read debug output for transform %s", transform.id)
            return TransformDebugResult(
                kind="python",
                captured_stdout=captured_stdout,
                error="Runner produced output but it could not be read.",
            )

    return TransformDebugResult(
        kind="python",
        preview_rows=safe_rows,
        captured_stdout=captured_stdout,
    )
