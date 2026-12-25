"""Recoverable, bounded text pages for ``run_python`` results and files."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from backend.core.agent.loop.model_payload import page_envelope
from backend.core.agent.run_python.session_executor import resolve_session_file

TEXT_PAGE_CHARS = 1_500
MAX_TEXT_PAGE_CHARS = 3_000
ERROR_PAGE_CHARS = 500
_READ_CHUNK_CHARS = 64 * 1024
_OUTPUT_REF_HEX_CHARS = 24


def attach_stdout_continuation(
    payload: dict[str, Any],
    *,
    workdir: Path,
    stdout: str,
    tool_call_id: str | None,
    capture_complete: bool,
) -> None:
    """Give oversized stdout a durable copy and a model-sized first page.

    ``payload`` remains the operator-facing result and therefore keeps the
    captured stdout in full. ``_llm_summary`` is the model-facing override:
    it is small enough to survive the ordinary tool-history budget and tells
    the agent exactly how to retrieve the next non-overlapping page.
    """

    if len(stdout) <= TEXT_PAGE_CHARS:
        return

    output_ref = _store_text(workdir, stdout, tool_call_id=tool_call_id, output_kind="stdout")
    model_payload = _compact_run_metadata(payload, workdir=workdir, tool_call_id=tool_call_id)
    model_payload.update(
        {
            "stdout": stdout[:TEXT_PAGE_CHARS],
            "stdout_page": page_envelope(total=len(stdout), offset=0, returned=TEXT_PAGE_CHARS),
            "stdout_capture_complete": capture_complete,
            "stdout_output_ref": output_ref,
            "continue_with": _continuation_call(
                output_ref=output_ref,
                offset=TEXT_PAGE_CHARS,
                limit=TEXT_PAGE_CHARS,
            ),
        }
    )
    model_payload["stdout_note"] = (
        "The full captured stdout is pageable with continue_with. Read every "
        "page before claiming complete coverage."
        if capture_complete
        else "The runtime stdout cap was reached. The captured prefix is pageable, "
        "but output beyond stdout_page.total was not retained; do not claim the "
        "original output was complete."
    )
    payload["_llm_summary"] = json.dumps(model_payload, default=str)


def read_text_page(workdir: Path, tool_input: dict[str, Any]) -> dict[str, Any]:
    """Read one character-addressed page from a session file or stdout copy."""

    path_value = str(tool_input.get("path") or "").strip()
    output_ref = str(tool_input.get("output_ref") or "").strip()
    if bool(path_value) == bool(output_ref):
        raise ValueError("pass exactly one of path or output_ref for read_text")

    offset = _bounded_integer(
        tool_input.get("text_offset"), name="text_offset", default=0, minimum=0
    )
    limit = _bounded_integer(
        tool_input.get("text_limit"),
        name="text_limit",
        default=TEXT_PAGE_CHARS,
        minimum=1,
        maximum=MAX_TEXT_PAGE_CHARS,
    )
    source = (
        resolve_session_file(workdir, path_value)
        if path_value
        else _resolve_stdout(workdir, output_ref)
    )
    try:
        page, total = _read_text_slice(source, offset=offset, limit=limit)
    except UnicodeDecodeError as exc:
        raise ValueError("read_text requires a UTF-8 text file") from exc

    if offset > total:
        raise ValueError(f"offset {offset} exceeds the text length {total}")
    result: dict[str, Any] = {
        "text": page,
        "page": page_envelope(total=total, offset=offset, returned=len(page)),
    }
    if path_value:
        result["path"] = path_value
    else:
        result["output_ref"] = output_ref
    next_offset = result["page"].get("next_offset")
    if next_offset is not None:
        result["continue_with"] = _continuation_call(
            path=path_value or None,
            output_ref=output_ref or None,
            offset=next_offset,
            limit=limit,
        )
    return result


def _store_text(
    workdir: Path,
    text: str,
    *,
    tool_call_id: str | None,
    output_kind: str,
) -> str:
    seed = f"{tool_call_id or text}:{output_kind}"
    output_ref = hashlib.sha256(seed.encode("utf-8")).hexdigest()[:_OUTPUT_REF_HEX_CHARS]
    target_dir = workdir.parent / "tool_outputs"
    target_dir.mkdir(parents=True, exist_ok=True)
    (target_dir / f"{output_ref}.txt").write_text(text, encoding="utf-8")
    return output_ref


def _compact_run_metadata(
    payload: dict[str, Any], *, workdir: Path, tool_call_id: str | None
) -> dict[str, Any]:
    """Keep the continuation envelope below the ordinary history budget."""

    compact: dict[str, Any] = {"ok": bool(payload.get("ok"))}
    for key in ("message", "stdout_truncated"):
        if key in payload:
            compact[key] = payload[key]
    error = payload.get("error")
    if isinstance(error, str) and len(error) > ERROR_PAGE_CHARS:
        error_ref = _store_text(
            workdir,
            error,
            tool_call_id=tool_call_id,
            output_kind="error",
        )
        compact.update(
            {
                "error": error[:ERROR_PAGE_CHARS],
                "error_page": page_envelope(total=len(error), offset=0, returned=ERROR_PAGE_CHARS),
                "error_output_ref": error_ref,
                "error_continue_with": _continuation_call(
                    output_ref=error_ref,
                    offset=ERROR_PAGE_CHARS,
                    limit=TEXT_PAGE_CHARS,
                ),
                "error_note": "The complete error is pageable with error_continue_with.",
            }
        )
    elif error is not None:
        compact["error"] = error
    paged_metadata: dict[str, list[Any]] = {}
    for key in ("files_created", "files_changed", "staged_inputs", "hosts_fetched"):
        value = payload.get(key)
        if isinstance(value, list) and value:
            if len(value) <= 2 and len(json.dumps(value, default=str)) <= 400:
                compact[key] = value
            else:
                paged_metadata[key] = value
                compact[f"{key}_total"] = len(value)
    if paged_metadata:
        metadata_ref = _store_text(
            workdir,
            json.dumps(paged_metadata, default=str),
            tool_call_id=tool_call_id,
            output_kind="metadata",
        )
        compact.update(
            {
                "run_metadata_output_ref": metadata_ref,
                "run_metadata_continue_with": _continuation_call(
                    output_ref=metadata_ref,
                    offset=0,
                    limit=TEXT_PAGE_CHARS,
                ),
                "run_metadata_note": (
                    "Complete oversized file/input/host metadata is pageable as JSON "
                    "with run_metadata_continue_with."
                ),
            }
        )
    return compact


def _read_text_slice(source: Path, *, offset: int, limit: int) -> tuple[str, int]:
    """Return one character slice while keeping memory bounded by the page."""

    total = 0
    collected = 0
    page_parts: list[str] = []
    with source.open("r", encoding="utf-8") as stream:
        while chunk := stream.read(_READ_CHUNK_CHARS):
            chunk_start = total
            total += len(chunk)
            page_start = max(offset - chunk_start, 0)
            page_remaining = limit - collected
            if page_remaining > 0 and page_start < len(chunk):
                part = chunk[page_start : page_start + page_remaining]
                page_parts.append(part)
                collected += len(part)
    return "".join(page_parts), total


def _resolve_stdout(workdir: Path, output_ref: str) -> Path:
    if len(output_ref) != _OUTPUT_REF_HEX_CHARS or any(
        char not in "0123456789abcdef" for char in output_ref
    ):
        raise ValueError("invalid run_python output_ref")
    target = workdir.parent / "tool_outputs" / f"{output_ref}.txt"
    if not target.is_file():
        raise ValueError("run_python output_ref was not found or has expired")
    return target


def _continuation_call(
    *,
    offset: int,
    limit: int,
    path: str | None = None,
    output_ref: str | None = None,
) -> dict[str, Any]:
    call_input: dict[str, Any] = {
        "action": "read_text",
        "text_offset": offset,
        "text_limit": limit,
    }
    if path:
        call_input["path"] = path
    if output_ref:
        call_input["output_ref"] = output_ref
    return {"tool": "run_python", "input": call_input}


def _bounded_integer(
    value: Any,
    *,
    name: str,
    default: int,
    minimum: int,
    maximum: int | None = None,
) -> int:
    if value is None:
        parsed = default
    elif isinstance(value, bool):
        raise ValueError(f"{name} must be an integer")
    else:
        try:
            parsed = int(value)
        except (TypeError, ValueError) as exc:
            raise ValueError(f"{name} must be an integer") from exc
    if parsed < minimum or (maximum is not None and parsed > maximum):
        suffix = f" and at most {maximum}" if maximum is not None else ""
        raise ValueError(f"{name} must be at least {minimum}{suffix}")
    return parsed


__all__ = [
    "MAX_TEXT_PAGE_CHARS",
    "TEXT_PAGE_CHARS",
    "attach_stdout_continuation",
    "read_text_page",
]
