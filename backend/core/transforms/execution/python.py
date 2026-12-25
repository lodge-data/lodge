"""Python transform executor.

Materializes a :class:`Transform` of ``kind="python"`` by running
its ``source_code`` in a sandboxed child process, loading the
declared inputs as pandas DataFrames, calling the user's
``transform(inputs)`` function, and persisting the resulting
DataFrame as a new ``DataTable`` asset.

Sandbox model:

- Subprocess isolation. The runner script
  (:mod:`backend.core.transforms.runners.python`) runs in a
  fresh Python interpreter with no inherited application-side
  state. The parent passes inputs via parquet files in a fresh
  tmpdir; the child writes its result to a tmpdir output path
  the parent reads back.
- Resource limits via ``resource.setrlimit`` set BEFORE any
  heavy import: RLIMIT_AS (memory), RLIMIT_CPU (cpu seconds),
  RLIMIT_FSIZE (output file size), RLIMIT_NPROC (process count
  to bound fork bombs). Linux honours these tightly; macOS dev
  treats some softly. Production runs Linux containers so the
  limits actually bind.
- Wall-clock timeout enforced by the parent via
  ``subprocess.run(timeout=...)``. On timeout the parent kills
  the subprocess; the parent maps that to a clean
  :class:`PythonExecutionError`.
- Restricted environment: the subprocess is given a minimal
  env (no PATH manipulation, no DB credentials, no S3 keys —
  the parent never serializes those into the child's env).
- **Network namespace isolation** on Linux via
  ``unshare --net`` when the container runtime permits it. The
  subprocess then runs in a fresh empty network namespace where
  every ``socket()`` returns ``ENETUNREACH`` — blocks ``urllib``,
  ``requests``, ``httpx``, raw socket, all of it. macOS dev and
  Docker deployments without CAP_SYS_ADMIN / unprivileged user
  namespaces fall back to direct invocation and log that the
  defense is unavailable.
- **Application module tree isolated** from the runner: the
  runner script is copied to the tmpdir on every invocation
  and invoked by absolute file path with PYTHONPATH stripped.
  User code cannot ``import backend.models.access.users`` or read
  any internal module from inside the runner.
- **Input row-count gate** + **output row/column caps** —
  bound parent-side memory before staging upstreams and after
  reading the runner's output parquet.
- Pyarrow pinned ≥14.0.1 (CVE-2023-47248) — the parent reads
  attacker-controlled parquet bytes after the runner exits.

What this executor does NOT defend against:

- Reading host filesystem inside the API container. The user
  Python can ``open('/etc/passwd')`` etc.; the API container
  itself does not carry secrets on disk (env-only), so
  filesystem reads inside the container have a bounded blast
  radius. Per-project chroot or seccomp isolation is
  infrastructure scope.
- CPU spinning that exceeds the wall-clock timeout but is
  inside the soft RLIMIT_CPU window. The parent kill kicks in
  via ``subprocess.run(timeout=...)``.

Cross-project input enforcement: each entry in
``transform.inputs`` is resolved to a ``DataTable`` row and the
project_id of every input MUST match the transform's project_id.
This is the same threat the SQL executor's
``_validate_project_scoped`` regex closes; here we enforce it at
the resolution layer, where the input declarations live.
"""

from __future__ import annotations

import logging
import tempfile
import time
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any, Optional

from sqlmodel import Session

from backend.core.transforms.execution.python_materialization import materialize_python_output
from backend.core.transforms.execution.runner_memory import runner_memory_mb_for_inputs
from backend.core.transforms.execution.sql import (
    TransformExecutionError,
    TransformResult,
)
from backend.core.transforms.input_resolution import (
    ResolvedTransformInput,
    resolve_transform_inputs,
    resolved_lineage_assets,
)
from backend.core.transforms.runners.errors import format_user_error, system_error_detail
from backend.core.transforms.runners.python_execution import run_python_source_in_subprocess
from backend.core.transforms.runners.python_input_validation import validate_literal_input_key_refs
from backend.core.transforms.runners.python_subprocess import run_python_subprocess
from backend.core.transforms.write_lock import hold_transform_write
from backend.models.tables.data_tables import DataTable
from backend.models.transforms import Transform, TransformKind
from backend.modules.transforms.metering import (
    OUTCOME_ERROR,
    OUTCOME_SUCCESS,
    record_usage_event,
    record_usage_event_isolated,
)

if TYPE_CHECKING:
    from backend.core.transforms.runners.stage_inputs import StagedInputs

logger = logging.getLogger(__name__)

_run_subprocess = run_python_subprocess


# Resource limits + timeouts. Generous enough for real research
# transforms; tight enough to bound a malicious or buggy script.
_DEFAULT_MEMORY_MB = 1024
_DEFAULT_CPU_SECONDS = 60
_DEFAULT_FILE_MB = 128
_DEFAULT_PROC_CAP = 64
# Wall-clock cap = CPU + grace. CPU limit alone misses sleeping
# processes (which don't accumulate CPU time). Without the wall
# clock, a transform calling ``time.sleep(1e9)`` would hang the
# parent until docker-level timeout.
_DEFAULT_WALLCLOCK_SECONDS = _DEFAULT_CPU_SECONDS + 30

_RUNNER_SOURCE = Path(__file__).parents[1] / "runners" / "python.py"

# Bound on input table size when staging into the parent process.
# The parent reads the upstream DataTable rows via SQL into a
# pandas DataFrame, then writes the parquet for the runner to
# consume. Without a cap, a 10M-row upstream would peak the API
# server's memory before the subprocess even starts.
_DEFAULT_INPUT_ROW_CAP = 5_000_000

# Bounds on the runner's output before pyarrow reads it back into
# the parent. RLIMIT_FSIZE caps the on-disk size; these bound the
# in-memory shape after deserialization (pandas DataFrames can
# expand many-fold over their parquet representation).
_DEFAULT_OUTPUT_ROW_CAP = 5_000_000
_DEFAULT_OUTPUT_COL_CAP = 1_024

# Caller-facing error messages — generic, mirrors the other
# transform executors' posture so raw stderr / runner output
# never reaches HTTP responses.
_MSG_NOT_PYTHON = "transform.kind must be 'python' for this executor"
_MSG_TIMEOUT = "transform exceeded the wall-clock timeout"
# Static prefixes used as the FIRST line of the caller-facing
# message; :func:`format_user_error` appends the runner-supplied
# detail (exception class, message, user-source frames) when the
# subprocess wrote an error file. Without a detail file we fall
# back to "<prefix>; see server logs" so operators still know
# where to look for system-level failures.
_MSG_NO_TRANSFORM_FN = "source must define `def transform(inputs): ...`"
_MSG_BAD_RETURN = "transform() must return a pandas DataFrame"
_MSG_USER_RAISED = "user code raised an exception"
_MSG_OUTPUT_BAD = "transform output is empty or unreadable"
_MSG_INPUT_TOO_LARGE = (
    "an input DataTable exceeds the size cap; transforms cannot read "
    "tables this large into the runner sandbox"
)
_MSG_INPUT_KEY_MISSING = "python source references an input name that is not available"
_MSG_OUTPUT_TOO_LARGE = (
    "transform output exceeds the row or column cap; tighten the "
    "transform or split into smaller outputs"
)
_MSG_BAD_OUTPUT_NAME = (
    "transform display_name produced an unsafe output table name; rename and retry"
)
_MSG_OUTPUT_COL = (
    "transform output has an unsafe column name; rename your DataFrame "
    "columns to lowercase identifiers before returning"
)
_MSG_EXEC_FAILED = "transform execution failed"


# Each runner exit code → caller-facing message prefix. Codes from
# the OS (137 SIGKILL on OOM, 152 RLIMIT_FSIZE, etc) all fall
# through to _MSG_EXEC_FAILED; the parent's logger.exception
# captures the raw signal for triage. The structured-error file
# (if written) provides the exception detail appended to these.
_EXIT_CODE_MESSAGES = {
    2: _MSG_NO_TRANSFORM_FN,
    3: _MSG_BAD_RETURN,
    4: _MSG_USER_RAISED,
    5: _MSG_EXEC_FAILED,
}


class PythonExecutionError(TransformExecutionError):
    """Subclass so the run endpoint can route python failures
    distinctly from SQL failures if the future scheduler / UI
    wants per-executor metrics. Inherits all the scrubbing
    behavior of the parent."""


def _resolve_inputs(
    session: Session,
    transform: Transform,
    *,
    row_cap: int | None = None,
) -> list[ResolvedTransformInput]:
    """Resolve each entry in ``transform.inputs`` into a named DataFrame source."""
    return resolve_transform_inputs(
        session,
        transform,
        require_names=True,
        row_cap=row_cap,
        error_cls=PythonExecutionError,
    )


def _validate_literal_input_key_refs(
    source_code: str,
    resolved: list[ResolvedTransformInput],
) -> None:
    validate_literal_input_key_refs(
        source_code,
        resolved,
        missing_message=_MSG_INPUT_KEY_MISSING,
        error_cls=PythonExecutionError,
    )


def _stage_inputs(
    session: Session,
    resolved: list[ResolvedTransformInput],
    tmpdir: Path,
    *,
    row_cap: int,
) -> "StagedInputs":
    """Thin wrapper around the shared staging helper. Pinned
    here so the call shape stays stable for the rest of the
    module; the actual logic lives in ``_stage_inputs.py`` and
    is shared with transform debugging."""
    from backend.core.transforms.runners.stage_inputs import stage_inputs_to_tmpdir

    return stage_inputs_to_tmpdir(
        session,
        resolved,
        tmpdir,
        row_cap=row_cap,
        too_large_message=_MSG_INPUT_TOO_LARGE,
        error_cls=PythonExecutionError,
    )


def _materialize_output(
    session: Session,
    transform: Transform,
    df: Any,
    *,
    snapshots: dict[str, tuple[uuid.UUID, uuid.UUID | None]],
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
) -> tuple[uuid.UUID, str, int, list[dict[str, str]], list[Any]]:
    return materialize_python_output(
        session,
        transform,
        df,
        snapshots=snapshots,
        downstream_policy=downstream_policy,
        materialization_context=materialization_context,
        error_cls=PythonExecutionError,
        bad_output_name_message=_MSG_BAD_OUTPUT_NAME,
        output_col_message=_MSG_OUTPUT_COL,
    )


def execute_python_transform(
    session: Session,
    transform: Transform,
    *,
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
    timeout_seconds: int = _DEFAULT_WALLCLOCK_SECONDS,
    memory_mb: int = _DEFAULT_MEMORY_MB,
    cpu_seconds: int = _DEFAULT_CPU_SECONDS,
    file_mb: int = _DEFAULT_FILE_MB,
    proc_cap: int = _DEFAULT_PROC_CAP,
    input_row_cap: int = _DEFAULT_INPUT_ROW_CAP,
    output_row_cap: int = _DEFAULT_OUTPUT_ROW_CAP,
    output_col_cap: int = _DEFAULT_OUTPUT_COL_CAP,
) -> TransformResult:
    """Materialize ``transform.source_code`` as a new DataTable
    by running the source in a sandboxed subprocess.

    The caller commits. Errors propagate as
    :class:`PythonExecutionError` (a :class:`TransformExecutionError`
    subclass) with caller-facing messages — the runner's stderr
    + returncode go into ``logger.exception`` only.

    Successful dispatches record metering in the caller's transaction so
    the transform update and its usage event commit atomically. Error-path
    metering uses an isolated session so it can survive the caller's rollback.
    """
    if transform.kind != TransformKind.PYTHON.value:
        # Pre-condition violation — internal API misuse, not a
        # real run. Don't meter.
        raise PythonExecutionError(_MSG_NOT_PYTHON)

    from backend.core.ops.spend_gate import assert_metered_quota
    from backend.modules.metering import METRIC_COMPUTE_MS

    assert_metered_quota(session, tenant_id=transform.tenant_id, metric=METRIC_COMPUTE_MS)
    hold_transform_write(session, transform.id)

    transform_id = transform.id
    project_id = transform.project_id
    tenant_id = transform.tenant_id
    outcome = OUTCOME_ERROR
    row_count_for_meter: Optional[int] = None
    # ``meter_extras`` is mutated by the inner function so the
    # finally block can pick up runner_exit_code + output_bytes
    # along whatever path the inner took (including error
    # paths — exit_code 137 from RLIMIT is exactly the kind of
    # signal operators want to see in the usage history).
    meter_extras: dict[str, Optional[int]] = {
        "runner_exit_code": None,
        "output_bytes": None,
    }
    started_at = time.perf_counter()
    try:
        result = _execute_python_transform_inner(
            session,
            transform,
            timeout_seconds=timeout_seconds,
            memory_mb=memory_mb,
            cpu_seconds=cpu_seconds,
            file_mb=file_mb,
            proc_cap=proc_cap,
            input_row_cap=input_row_cap,
            output_row_cap=output_row_cap,
            output_col_cap=output_col_cap,
            meter_extras=meter_extras,
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
        )
        outcome = OUTCOME_SUCCESS
        row_count_for_meter = result.row_count
        return result
    finally:
        usage: dict[str, Any] = {
            "kind": TransformKind.PYTHON.value,
            "outcome": outcome,
            "duration_ms": int((time.perf_counter() - started_at) * 1000),
            "output_row_count": row_count_for_meter,
            "runner_exit_code": meter_extras["runner_exit_code"],
            "output_bytes": meter_extras["output_bytes"],
        }
        if outcome == OUTCOME_SUCCESS:
            record_usage_event(session, transform=transform, **usage)
        else:
            record_usage_event_isolated(
                transform_id=transform_id, project_id=project_id, tenant_id=tenant_id, **usage
            )


def _execute_python_transform_inner(
    session: Session,
    transform: Transform,
    *,
    timeout_seconds: int,
    memory_mb: int,
    cpu_seconds: int,
    file_mb: int,
    proc_cap: int,
    input_row_cap: int,
    output_row_cap: int,
    output_col_cap: int,
    meter_extras: dict[str, Optional[int]],
    downstream_policy: str | None = None,
    materialization_context: dict[str, Any] | None = None,
) -> TransformResult:
    """Body of :func:`execute_python_transform` — extracted so
    the public wrapper carries the metering try/finally
    without indenting 100 lines."""
    resolved = _resolve_inputs(session, transform, row_cap=input_row_cap)
    _validate_literal_input_key_refs(transform.source_code, resolved)

    with tempfile.TemporaryDirectory(prefix="transform_py_") as tmp_str:
        tmpdir = Path(tmp_str)
        try:
            staged = _stage_inputs(session, resolved, tmpdir, row_cap=input_row_cap)
        except PythonExecutionError:
            raise
        except Exception as exc:
            logger.exception("failed to stage inputs for python transform %s", transform.id)
            raise PythonExecutionError(
                format_user_error(
                    _MSG_EXEC_FAILED,
                    system_error_detail(exc, "input_staging"),
                )
            ) from exc

        # Size the runner's address-space limit from what was actually staged,
        # not from a constant that cannot know whether the input is a thousand
        # integers or 250 MB of fetched HTML.
        effective_memory_mb = runner_memory_mb_for_inputs(
            staged.uncompressed_bytes, requested_mb=memory_mb
        )
        if effective_memory_mb != memory_mb:
            logger.info(
                "transform %s: runner memory %d MB -> %d MB for %d staged input bytes",
                transform.id,
                memory_mb,
                effective_memory_mb,
                staged.uncompressed_bytes,
            )

        output_df = run_python_source_in_subprocess(
            transform_id=transform.id,
            source_code=transform.source_code,
            tmpdir=tmpdir,
            runner_source=_RUNNER_SOURCE,
            inputs_path=staged.manifest_path,
            timeout_seconds=timeout_seconds,
            memory_mb=effective_memory_mb,
            cpu_seconds=cpu_seconds,
            file_mb=file_mb,
            proc_cap=proc_cap,
            output_row_cap=output_row_cap,
            output_col_cap=output_col_cap,
            meter_extras=meter_extras,
            error_cls=PythonExecutionError,
            timeout_message=_MSG_TIMEOUT,
            output_bad_message=_MSG_OUTPUT_BAD,
            output_too_large_message=_MSG_OUTPUT_TOO_LARGE,
            exec_failed_message=_MSG_EXEC_FAILED,
            exit_code_messages=_EXIT_CODE_MESSAGES,
        )

    try:
        output_id, output_pg, row_count, columns_meta, granular_lineage = _materialize_output(
            session,
            transform,
            output_df,
            snapshots=staged.snapshots,
            downstream_policy=downstream_policy,
            materialization_context=materialization_context,
        )
    except TransformExecutionError:
        raise
    except Exception as exc:
        logger.exception("failed to materialize python transform %s output", transform.id)
        raise PythonExecutionError(
            format_user_error(
                _MSG_EXEC_FAILED,
                system_error_detail(exc, "output_materialization"),
            )
        ) from exc

    output_dt = session.get(DataTable, output_id)
    if output_dt is None or output_dt.live_transaction_id is None:
        logger.error(
            "python transform %s output missing live transaction after materialization",
            transform.id,
        )
        raise PythonExecutionError(
            format_user_error(
                _MSG_EXEC_FAILED,
                system_error_detail("MissingMaterializedOutput", "materialization_validation"),
            )
        )

    # Single shared post-execute helper.
    from backend.core.transforms.lineage import finalize_transform_run

    finalize_transform_run(
        session,
        transform,
        output_asset_kind="datatable",
        output_asset_id=output_id,
        row_count=row_count,
        granular_lineage=granular_lineage,
        output_transaction_id=output_dt.live_transaction_id,
        downstream_policy=downstream_policy,
        resolved_input_assets=resolved_lineage_assets(resolved),
        materialization_context=materialization_context,
    )

    logger.info(
        "Python transform materialized: id=%s output=%s rows=%d",
        transform.id,
        output_pg,
        row_count,
    )
    return TransformResult(
        output_datatable_id=output_id,
        pg_table_name=output_pg,
        row_count=row_count,
        columns=columns_meta,
    )


__all__ = [
    "PythonExecutionError",
    "execute_python_transform",
]
