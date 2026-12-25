"""Strict parsing for Codex visual document responses."""

from __future__ import annotations

import json
from typing import Any


class CodexResponseError(ValueError):
    """A Codex response did not satisfy the visual extraction contract."""


class CodexBlankResponseError(CodexResponseError):
    """A Codex response left its transcription empty.

    Usually a transient Codex failure on a page that has text, so worth
    one retry; but a near-blank scan can honestly transcribe to nothing,
    so the caller decides what a blank that survives the retry means.
    """


def parse_strict_response(
    raw: str, *, required: set[str], allow_blank: bool = False
) -> dict[str, Any]:
    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise CodexResponseError("Codex returned invalid extraction JSON") from exc
    if not isinstance(parsed, dict) or not required.issubset(parsed):
        raise CodexResponseError("Codex extraction response violated its schema")
    if "transcription" in required:
        _require_string(parsed, "transcription", allow_blank=allow_blank)
        _require_string_list(parsed, "uncertainties")
        blocks = parsed.get("blocks")
        if not isinstance(blocks, list) or any(
            not isinstance(block, dict)
            or set(block) != {"kind", "position", "text"}
            or any(not isinstance(block[key], str) for key in ("kind", "position", "text"))
            for block in blocks
        ):
            raise CodexResponseError("Codex extraction blocks violated their schema")
    else:
        _require_string(parsed, "corrected_transcription", allow_blank=allow_blank)
        _require_string_list(parsed, "issues")
    if not isinstance(parsed.get("needs_review"), bool):
        raise CodexResponseError("Codex extraction review flag violated its schema")
    return parsed


def _require_string(parsed: dict[str, Any], key: str, *, allow_blank: bool) -> None:
    value = parsed.get(key)
    if not isinstance(value, str):
        raise CodexResponseError(f"Codex extraction field {key} must be a string")
    if not allow_blank and not value.strip():
        raise CodexBlankResponseError(f"Codex extraction field {key} must not be blank")


def _require_string_list(parsed: dict[str, Any], key: str) -> None:
    value = parsed.get(key)
    if not isinstance(value, list) or any(not isinstance(item, str) for item in value):
        raise CodexResponseError(f"Codex extraction field {key} must be a string list")


__all__ = ["CodexBlankResponseError", "CodexResponseError", "parse_strict_response"]
