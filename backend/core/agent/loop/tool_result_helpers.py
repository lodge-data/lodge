"""Tool-result parsing and error classification for the core agent loop."""

import json


def _tool_error_message(result: object) -> str | None:
    if not isinstance(result, dict):
        return None
    error = result.get("error")
    if isinstance(error, str) and error.strip():
        return error.strip()
    return None


def _tool_result_has_evidence(result: object) -> bool:
    """Return true when a source-ref-required tool produced citeable evidence."""
    if not isinstance(result, dict):
        return bool(result)
    if _tool_error_message(result):
        return False
    for key in (
        "results",
        "entities",
        "rows",
        "chunks",
        "evidence",
        "nodes",
        "edges",
        "path",
    ):
        if key in result:
            value = result[key]
            if isinstance(value, (list, tuple)):
                return len(value) > 0
            if isinstance(value, dict):
                return len(value) > 0
            return value is not None
    return False


def _parse_tool_result(result_str: str, *, is_error: bool) -> object:
    try:
        parsed = json.loads(result_str)
    except json.JSONDecodeError:
        return {"error" if is_error else "content": result_str}
    if isinstance(parsed, dict):
        if is_error and not _tool_error_message(parsed):
            return {"error": result_str}
        return parsed
    if is_error:
        return {"error": parsed}
    return parsed
