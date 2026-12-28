"""Validation helpers for transform API schemas."""

from __future__ import annotations

import json
import uuid
from typing import Any, Optional

from backend.models.transforms.storage import (
    MAX_INPUTS,
    MAX_OPERATION_CONFIG_BYTES,
    MAX_SOURCE_CODE_BYTES,
    TransformKind,
    TransformOperationKind,
)
from backend.modules.transforms.operation_registry import (
    TransformOperationValidationError,
    normalize_operation_config_shape,
)


def _validate_kind(value: str) -> str:
    try:
        TransformKind(value)
    except ValueError as exc:
        valid = ", ".join(k.value for k in TransformKind)
        raise ValueError(f"kind must be one of: {valid} (got {value!r})") from exc
    return value


def _validate_operation_kind(value: str) -> str:
    try:
        TransformOperationKind(value)
    except ValueError as exc:
        valid = ", ".join(k.value for k in TransformOperationKind)
        raise ValueError(f"operation_kind must be one of: {valid} (got {value!r})") from exc
    return value


def _validate_source_code(value: str) -> str:
    if len(value.encode("utf-8")) > MAX_SOURCE_CODE_BYTES:
        raise ValueError(
            f"source_code exceeds {MAX_SOURCE_CODE_BYTES} byte cap; "
            "split the transform or move large data to upstream assets."
        )
    return value


def _validate_python_source(source_code: str) -> None:
    """Validate Lodge's Python transform callable contract."""
    if not source_code.strip():
        return

    import ast

    try:
        tree = ast.parse(source_code)
    except SyntaxError as exc:
        raise ValueError(f"python source is not valid Python: {exc}") from exc

    transform_defs = [
        node
        for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name == "transform"
    ]
    if len(transform_defs) != 1:
        raise ValueError(
            "python transforms must define exactly one top-level function "
            "`def transform(inputs): ...`; read DataFrame inputs with "
            '`inputs["<input_name>"]`. Positional parameters for individual '
            "inputs are not supported."
        )

    transform_def = transform_defs[0]
    if isinstance(transform_def, ast.AsyncFunctionDef):
        raise ValueError(
            "python transform function must be synchronous: "
            "`def transform(inputs): ...`, not `async def transform(...)`."
        )

    args = transform_def.args
    valid_signature = (
        not args.posonlyargs
        and len(args.args) == 1
        and args.args[0].arg == "inputs"
        and args.vararg is None
        and not args.kwonlyargs
        and args.kwarg is None
        and not args.defaults
    )
    if not valid_signature:
        raise ValueError(
            "python transform function must have the exact signature "
            "`def transform(inputs): ...`; access upstream DataFrames as "
            '`inputs["<input_name>"]`. Do not define one argument per input.'
        )


ROW_SOURCES_COLUMN = "__lodge_row_sources"

UNTRACED_ROWS_WARNING = (
    "SOURCES WILL NOT BE TRACEABLE: this Python transform never returns a "
    "__lodge_row_sources column, so every value built from its output stops at this step "
    "and nobody can click through to the row it came from. Return the column with, for "
    'each output row, a JSON list of the input rows it was built from: [{"input": '
    '"<input name>", "row_id": "<that input row\'s __row_id>"}]. Every input DataFrame '
    "has __row_id."
)


def transform_source_warnings(
    *, kind: str, source_code: str, inputs: list[dict[str, Any]]
) -> list[str]:
    """What a saved transform will do wrong without failing.

    SQL is traced by Lodge. Python is traced only when the code names its own
    sources, so code that never mentions the column cannot be. A transform with
    no code yet, or no inputs to name, has nothing to say.
    """
    if kind != TransformKind.PYTHON.value or not source_code.strip() or not inputs:
        return []
    import ast

    try:
        tree = ast.parse(source_code)
    except (SyntaxError, ValueError):
        return []
    for node in ast.walk(tree):
        if isinstance(node, ast.Constant) and node.value == ROW_SOURCES_COLUMN:
            return []
        if isinstance(node, ast.keyword) and node.arg == ROW_SOURCES_COLUMN:
            return []
    return [UNTRACED_ROWS_WARNING]


def _validate_operation_config(value: dict[str, Any]) -> dict[str, Any]:
    try:
        size = len(json.dumps(value).encode("utf-8"))
    except (TypeError, ValueError) as exc:
        raise ValueError("operation_config must be JSON-serializable") from exc
    if size > MAX_OPERATION_CONFIG_BYTES:
        raise ValueError(
            f"operation_config exceeds {MAX_OPERATION_CONFIG_BYTES} byte cap; "
            "store large context in an upstream asset and reference it from inputs."
        )
    return value


def _normalize_operation_contract(
    *,
    kind: str,
    operation_kind: str,
    operation_config: dict[str, Any],
) -> dict[str, Any]:
    try:
        return normalize_operation_config_shape(
            transform_kind=kind,
            operation_kind=operation_kind,
            operation_config=operation_config,
        )
    except TransformOperationValidationError as exc:
        raise ValueError(str(exc)) from exc


def _validate_schedule_cron(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    trimmed = value.strip()
    if not trimmed:
        return None
    try:
        from croniter import CroniterBadCronError, croniter  # type: ignore[import-untyped]

        if not croniter.is_valid(trimmed):
            raise ValueError(f"schedule_cron is not a valid cron expression: {trimmed!r}")
    except CroniterBadCronError as exc:
        raise ValueError(f"schedule_cron parse error: {exc}") from exc
    return trimmed


def _validate_inputs(value: list[dict[str, Any]]) -> list[dict[str, Any]]:
    if len(value) > MAX_INPUTS:
        raise ValueError(f"inputs must contain at most {MAX_INPUTS} entries (got {len(value)})")
    for i, entry in enumerate(value):
        if not isinstance(entry, dict):
            raise ValueError(f"inputs[{i}] must be an object, got {type(entry).__name__}")
        if "kind" not in entry:
            raise ValueError(f"inputs[{i}] must carry a 'kind' key")
        if _is_query_input_shape(entry):
            continue
        if "id" not in entry:
            raise ValueError(f"inputs[{i}] must carry an 'id' key")
        try:
            uuid.UUID(str(entry["id"]))
        except (ValueError, TypeError) as exc:
            raise ValueError(f"inputs[{i}].id must be a valid UUID (got {entry['id']!r})") from exc
    return value


def _is_query_input_shape(entry: dict[str, Any]) -> bool:
    return entry.get("mode") == "query" or "where" in entry or "query" in entry
