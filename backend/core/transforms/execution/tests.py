"""Transform test runner.

Executes a :class:`TransformTest` against its parent transform's
``source_code`` using the fixture inputs in place of production
DataTables, then compares the output DataFrame against the
declared expected rows. Returns a :class:`TestRunResult` the
caller persists onto the test row's last_outcome / last_error
/ last_actual_output snapshot.

Why reuse the production subprocess sandbox:

A test that exercises a different code path than production
gives less meaningful confidence — a green test would be
compatible with a failing production run if the test mode
diverged from the real executor's environment. The runner here
copies the Python runner script into
a tmpdir, stages fixture DataFrames as parquet (same shape as
the production ``_stage_inputs`` writes), invokes
``_run_subprocess`` (the same helper the Python executor uses),
and reads the output parquet back. Same
RLIMIT_*, same network
namespace, same env-stripping. The only difference: inputs
come from JSONB rows, not from a SELECT.

SQL transforms run via Postgres CTAS in production. That path
can't be replayed against fixture DataFrames without a
CREATE TEMP TABLE for each input — a non-trivial refactor.
For v1, SQL test execution is not yet implemented; the
runner short-circuits SQL kinds with a clear error so
operators see the limitation up front.
"""

from __future__ import annotations

import json
import logging
import math
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, NamedTuple

from sqlmodel import Session

from backend.core.transforms.execution.python import _run_subprocess
from backend.models.transforms import Transform, TransformKind
from backend.models.transforms.tests import TransformTest

logger = logging.getLogger(__name__)


# Caller-facing error messages — generic so a test that
# happens to surface raw psycopg2 / boto3 strings doesn't
# leak config into operator-visible output.
_MSG_NO_TRANSFORM = "test references a transform that no longer exists"
_MSG_SQL_NOT_SUPPORTED = (
    "SQL transform tests are not supported in this build — fixture-based "
    "execution against Postgres CTAS is not yet implemented"
)
_MSG_KIND_UNKNOWN = "transform.kind has no test runner in this build"
_MSG_INPUTS_BUILD_FAILED = "could not build DataFrames from fixture_inputs; check shape"
_MSG_TIMEOUT = "test exceeded the wall-clock timeout"
_MSG_RUNNER_FAILED = "transform runner failed during the test; see server logs"
_MSG_OUTPUT_BAD = "transform produced no readable output parquet"


# Defaults mirror the Python executor. Tests run
# with the same caps as production so a transform that OOMs in
# tests OOMs in production for the same reason.
_DEFAULT_MEMORY_MB = 1024
_DEFAULT_CPU_SECONDS = 60
_DEFAULT_FILE_MB = 128
_DEFAULT_PROC_CAP = 64
_DEFAULT_WALLCLOCK_SECONDS = _DEFAULT_CPU_SECONDS + 30


_RUNNERS_DIR = Path(__file__).parents[1] / "runners"
_PYTHON_RUNNER = _RUNNERS_DIR / "python.py"


class TestRunResult(NamedTuple):
    """Outcome of one test run.

    ``outcome``:
    - ``"pass"`` — actual rows match expected (order-independent)
    - ``"fail"`` — execution succeeded but rows diverged
    - ``"error"`` — execution itself failed (timeout / runner
      exit / shape error). Caller persists ``last_error`` so
      operators see the cause without re-running.
    """

    outcome: str  # "pass" | "fail" | "error"
    actual_output: list[dict[str, Any]] | None
    error: str | None
    diff_summary: dict[str, Any] | None


def _rows_to_dataframe(rows):
    """Build a pandas DataFrame from an array of row dicts.

    Empty rows produce a no-column DataFrame — by design. The
    runner has no fixture-side schema declaration, so we can't
    fabricate column metadata. Operators who want to test the
    empty-input edge case need their transform to handle a
    no-column input gracefully (or seed the fixture with at
    least one row to define the column shape)."""
    import pandas as pd

    if not rows:
        return pd.DataFrame()
    return pd.DataFrame(rows)


def _stage_fixture_inputs(
    fixture_inputs: dict[str, list[dict[str, Any]]],
    tmpdir: Path,
) -> Path:
    """Same on-disk layout as the production
    ``_stage_inputs`` (parquet file per input + inputs.json
    metadata) so the runner script doesn't know it's running
    a test vs a production materialization."""
    inputs_meta: list[dict[str, str]] = []
    for name, rows in fixture_inputs.items():
        df = _rows_to_dataframe(rows)
        parquet_path = tmpdir / f"in_{name}.parquet"
        df.to_parquet(parquet_path, engine="pyarrow", index=False)
        inputs_meta.append({"name": name, "path": parquet_path.name})

    meta_path = tmpdir / "inputs.json"
    meta_path.write_text(json.dumps(inputs_meta))
    return meta_path


def _df_to_rows(df) -> list[dict[str, Any]]:
    """Coerce a DataFrame to JSON-safe row dicts (numpy scalars
    → native types, NaN → None). Mirrors the runner's coercion
    so the wire shape lines up with what the comparator and the
    stored last_actual_output expect."""
    import math

    raw = df.to_dict(orient="records")
    coerced: list[dict[str, Any]] = []
    for r in raw:
        out: dict[str, Any] = {}
        for k, v in r.items():
            if hasattr(v, "item"):  # numpy scalar
                out[str(k)] = v.item()
            elif isinstance(v, float) and math.isnan(v):
                out[str(k)] = None
            else:
                out[str(k)] = v
        coerced.append(out)
    return coerced


def _canon_value(v: Any) -> Any:
    """Recursive JSON-canonical projection of a single cell.

    Defends against three false-fail vectors that ``repr`` had:

    - ``1`` vs ``1.0``: pandas often promotes integer columns
      to float when any cell is NaN/null. Operators round-trip
      expected rows through JSONB where ints stay ints. Coerce
      whole-number floats back to int so the two paths match.
    - Nested dict iteration order: ``repr({"b":1,"a":2})``
      depends on insertion order. Sort keys recursively so two
      rows with semantically-identical nested objects compare
      equal regardless of how the upstream serializer ordered
      their keys.
    - Native non-JSON types: numpy scalars are coerced upstream
      by ``_df_to_rows``; for anything else (Decimal, set, ...)
      ``repr`` is the last-resort fallback.
    """
    if v is None:
        return None
    if isinstance(v, bool):
        return ("bool", v)
    if isinstance(v, float):
        if math.isnan(v):
            return None
        if v.is_integer():
            return ("num", int(v))
        return ("num", v)
    if isinstance(v, int):
        return ("num", v)
    if isinstance(v, str):
        return ("str", v)
    if isinstance(v, dict):
        return ("dict", tuple(sorted((str(k), _canon_value(vv)) for k, vv in v.items())))
    if isinstance(v, (list, tuple)):
        return ("list", tuple(_canon_value(vv) for vv in v))
    return ("other", repr(v))


def _normalize_row(row: dict[str, Any]) -> tuple:
    """Hashable key for order-independent row comparison.

    Top-level keys are sorted; values pass through
    :func:`_canon_value` so int/float-of-equal-magnitude and
    nested dicts in different insertion order compare equal.
    """
    return tuple(sorted((str(k), _canon_value(v)) for k, v in row.items()))


def _compare_rows(
    actual: list[dict[str, Any]],
    expected: list[dict[str, Any]],
) -> dict[str, Any]:
    """Order-independent multiset comparison. Returns a diff
    summary dict — empty when actual matches expected."""
    actual_keys = [_normalize_row(r) for r in actual]
    expected_keys = [_normalize_row(r) for r in expected]

    actual_count: dict[tuple, int] = {}
    for k in actual_keys:
        actual_count[k] = actual_count.get(k, 0) + 1
    expected_count: dict[tuple, int] = {}
    for k in expected_keys:
        expected_count[k] = expected_count.get(k, 0) + 1

    missing_count = 0  # rows in expected but not in actual
    extra_count = 0  # rows in actual but not in expected
    all_keys = set(actual_count) | set(expected_count)
    for key in all_keys:
        delta = actual_count.get(key, 0) - expected_count.get(key, 0)
        if delta > 0:
            extra_count += delta
        elif delta < 0:
            missing_count += -delta

    summary: dict[str, Any] = {
        "actual_row_count": len(actual),
        "expected_row_count": len(expected),
    }
    if missing_count or extra_count:
        summary["rows_missing"] = missing_count
        summary["rows_extra"] = extra_count
    return summary


def run_test(session: Session, test: TransformTest) -> TestRunResult:
    """Execute the transform against the test's fixture and
    return a :class:`TestRunResult`. Caller persists the result
    onto the test row + commits.

    SQL transforms are not supported in this build — the
    runner returns ``outcome="error"`` with a clear message.
    Python transforms run through the same
    subprocess sandbox as production.
    """
    transform = session.get(Transform, test.transform_id)
    if transform is None:
        return TestRunResult(
            outcome="error",
            actual_output=None,
            error=_MSG_NO_TRANSFORM,
            diff_summary=None,
        )

    if transform.kind == TransformKind.SQL.value:
        return TestRunResult(
            outcome="error",
            actual_output=None,
            error=_MSG_SQL_NOT_SUPPORTED,
            diff_summary=None,
        )
    if transform.kind == TransformKind.PYTHON.value:
        runner_source = _PYTHON_RUNNER
    else:
        return TestRunResult(
            outcome="error",
            actual_output=None,
            error=_MSG_KIND_UNKNOWN,
            diff_summary=None,
        )

    with tempfile.TemporaryDirectory(prefix="transform_test_") as tmp_str:
        tmpdir = Path(tmp_str)
        try:
            inputs_path = _stage_fixture_inputs(test.fixture_inputs, tmpdir)
        except Exception:
            logger.exception("failed to stage fixture inputs for test %s", test.id)
            return TestRunResult(
                outcome="error",
                actual_output=None,
                error=_MSG_INPUTS_BUILD_FAILED,
                diff_summary=None,
            )

        runner_path = tmpdir / runner_source.name
        shutil.copyfile(runner_source, runner_path)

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
                timeout_seconds=_DEFAULT_WALLCLOCK_SECONDS,
                memory_mb=_DEFAULT_MEMORY_MB,
                cpu_seconds=_DEFAULT_CPU_SECONDS,
                file_mb=_DEFAULT_FILE_MB,
                proc_cap=_DEFAULT_PROC_CAP,
            )
        except subprocess.TimeoutExpired:
            logger.warning(
                "transform test %s exceeded wall-clock timeout",
                test.id,
            )
            return TestRunResult(
                outcome="error",
                actual_output=None,
                error=_MSG_TIMEOUT,
                diff_summary=None,
            )
        except OSError:
            logger.exception("failed to spawn runner for test %s", test.id)
            return TestRunResult(
                outcome="error",
                actual_output=None,
                error=_MSG_RUNNER_FAILED,
                diff_summary=None,
            )

        if completed.returncode != 0:
            logger.warning(
                "transform test %s runner exit=%s stderr=%r",
                test.id,
                completed.returncode,
                completed.stderr[-2048:] if completed.stderr else "",
            )
            # User-attributable failure detail makes test triage
            # self-diagnosing: the test row's error column tells
            # the user which assertion/exception fired inside
            # their transform without them needing to dig logs.
            from backend.core.transforms.runners.errors import (
                STRUCTURED_ERROR_EXIT_CODES,
                format_user_error,
                read_runner_error,
            )

            if completed.returncode in STRUCTURED_ERROR_EXIT_CODES:
                detail = read_runner_error(error_path)
                err_msg = format_user_error(_MSG_RUNNER_FAILED, detail)
            else:
                err_msg = _MSG_RUNNER_FAILED
            return TestRunResult(
                outcome="error",
                actual_output=None,
                error=err_msg,
                diff_summary=None,
            )

        if not output_path.exists() or output_path.stat().st_size == 0:
            return TestRunResult(
                outcome="error",
                actual_output=None,
                error=_MSG_OUTPUT_BAD,
                diff_summary=None,
            )

        try:
            import pandas as pd

            output_df = pd.read_parquet(output_path, engine="pyarrow")
        except Exception:
            logger.exception("failed to read transform test %s output parquet", test.id)
            return TestRunResult(
                outcome="error",
                actual_output=None,
                error=_MSG_OUTPUT_BAD,
                diff_summary=None,
            )

    actual_rows = _df_to_rows(output_df)
    diff_summary = _compare_rows(actual_rows, test.expected_output)
    if "rows_missing" in diff_summary or "rows_extra" in diff_summary:
        outcome = "fail"
    else:
        outcome = "pass"
    logger.info(
        "transform test %s outcome=%s rows_actual=%d rows_expected=%d",
        test.id,
        outcome,
        len(actual_rows),
        len(test.expected_output),
    )
    return TestRunResult(
        outcome=outcome,
        actual_output=actual_rows,
        error=None,
        diff_summary=diff_summary,
    )


__all__ = [
    "TestRunResult",
    "run_test",
]
