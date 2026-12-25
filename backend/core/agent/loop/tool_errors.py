"""Normalize tool errors and guard duplicate calls in one model response."""

from __future__ import annotations

import json
from copy import deepcopy
from dataclasses import dataclass
from typing import Any

from backend.core.llm.base import TRUNCATION_FINISH_REASONS

# Ordered (kind, lowercase substring markers). First matching kind wins,
# so the more specific buckets (contract, infra) come before the broad
# argument-shaped ones.
_ERROR_KIND_MARKERS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("contract", ("provenance contract", "citation contract")),
    (
        "infra",
        (
            "errno",
            "connection",
            "timed out",
            "timeout",
            "server logs",
            "internal error",
            "unavailable",
            "rate limit",
            "too many requests",
            "resource_exhausted",
            "quota",
        ),
    ),
    (
        "not_found",
        (
            "not found",
            "no such",
            "does not exist",
            "doesn't exist",
            "not accessible",
            "not open in this conversation",
        ),
    ),
    ("conflict", ("already", "conflict", "duplicate")),
    (
        "invalid_args",
        (
            "invalid",
            "not a valid",
            "is required",
            "must be",
            "must reference",
            "unknown tool",
            "missing",
            "provide ",
        ),
    ),
)

# Markers indicating an infra error is transient: an identical retry
# could plausibly succeed. Permanent infra faults (e.g. "see server
# logs", "[Errno 8]") stay non-retryable so the model reports a blocker
# instead of flailing.
_TRANSIENT_INFRA_MARKERS = (
    "timeout",
    "timed out",
    "temporarily",
    "rate limit",
    "too many requests",
    "resource_exhausted",
    "quota",
    "connection",
    "unavailable",
)


def classify_error_kind(error: str) -> str | None:
    """Best-effort error taxonomy bucket, or ``None`` when underivable."""
    lowered = error.lower()
    for kind, markers in _ERROR_KIND_MARKERS:
        if any(marker in lowered for marker in markers):
            return kind
    return None


def _error_is_retryable(error: str, kind: str | None) -> bool:
    if kind != "infra":
        return False
    lowered = error.lower()
    return any(marker in lowered for marker in _TRANSIENT_INFRA_MARKERS)


def normalize_tool_error(parsed_result: Any) -> dict[str, Any]:
    """Return an error payload with ``error`` (str), ``error_kind`` where
    derivable, and ``retryable`` (bool).

    Tool-provided ``error_kind``/``retryable`` fields are preserved; only
    missing fields are filled in. Idempotent.
    """
    if isinstance(parsed_result, dict):
        normalized = dict(parsed_result)
    else:
        normalized = {"error": parsed_result}
    error = normalized.get("error")
    if not isinstance(error, str):
        error = json.dumps(error, default=str)
    error = error.strip() or "unknown tool error"
    normalized["error"] = error
    if "error_kind" not in normalized:
        kind = classify_error_kind(error)
        if kind is not None:
            normalized["error_kind"] = kind
    if "retryable" not in normalized:
        kind_value = normalized.get("error_kind")
        normalized["retryable"] = _error_is_retryable(
            error,
            kind_value if isinstance(kind_value, str) else None,
        )
    return normalized


def _canonical_args(tool_input: dict[str, Any]) -> str:
    return json.dumps(tool_input, sort_keys=True, separators=(",", ":"), default=str)


@dataclass(frozen=True)
class CachedToolResult:
    """One completed call that can satisfy an identical call in the same response."""

    is_error: bool
    llm_override: str | None
    parsed_result: Any
    result_str: str
    ui_result: Any


class SameResponseCallCache:
    """Coalesce exact duplicate calls emitted in one assistant response.

    The calls are already concurrent from the model's point of view: no tool
    result or other state change can occur between them. Executing an exact
    duplicate therefore cannot improve reasoning, while a mutating tool could
    repeat an external side effect. Distinct calls remain fully supported.

    Every provider call id still receives its own tool-result message. The
    duplicate gets a copy of the first call's complete model-facing result and
    operator-facing result, so strict Responses and chat-completions protocols
    remain valid without discarding data.
    """

    def __init__(self) -> None:
        self._results: dict[tuple[str, str], CachedToolResult] = {}

    @staticmethod
    def _signature(tool_name: str, tool_input: dict[str, Any]) -> tuple[str, str]:
        return tool_name, _canonical_args(tool_input)

    def get(self, tool_name: str, tool_input: dict[str, Any]) -> CachedToolResult | None:
        cached = self._results.get(self._signature(tool_name, tool_input))
        if cached is None:
            return None
        return CachedToolResult(
            is_error=cached.is_error,
            llm_override=cached.llm_override,
            parsed_result=deepcopy(cached.parsed_result),
            result_str=cached.result_str,
            ui_result=deepcopy(cached.ui_result),
        )

    def store(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
        *,
        is_error: bool,
        llm_override: str | None,
        parsed_result: Any,
        result_str: str,
        ui_result: Any,
    ) -> None:
        self._results.setdefault(
            self._signature(tool_name, tool_input),
            CachedToolResult(
                is_error=is_error,
                llm_override=llm_override,
                parsed_result=deepcopy(parsed_result),
                result_str=result_str,
                ui_result=deepcopy(ui_result),
            ),
        )


GOAL_BUDGET_LIMITED_ERROR: dict[str, Any] = {
    "error": (
        "The active goal reached its operator-configured token budget "
        "before this tool call could execute."
    ),
    "error_kind": "goal_budget_limited",
    "retryable": False,
}


def truncated_arguments_error(finish_reason: str | None) -> dict[str, Any]:
    """Explain an unparseable tool payload in terms the model can act on."""

    if finish_reason in TRUNCATION_FINISH_REASONS:
        return {
            "error": (
                "This tool call was cut off at the model's output limit before its "
                "arguments finished, so nothing ran. Send the same call again with a "
                "smaller payload: patch one file per call, and prefer a patch over "
                "rewriting a whole file."
            ),
            "error_kind": "tool_arguments_truncated",
            "retryable": True,
        }
    return {
        "error": (
            "This tool call's arguments were not valid JSON, so nothing ran. "
            "Send the call again with a well-formed arguments object."
        ),
        "error_kind": "tool_arguments_invalid",
        "retryable": True,
    }
