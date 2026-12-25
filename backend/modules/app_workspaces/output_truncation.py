"""Codex-style bounding for diagnostic output shown to the model.

Ported from ``codex-rs/utils/output-truncation`` and
``codex-rs/core/src/unified_exec/head_tail_buffer.rs``. Two properties matter
and neither is optional:

* the middle is dropped, never the tail -- a build log's last lines are where
  the failure is, so head-only truncation throws away the answer;
* the model is told what it is missing, so it can narrow its query rather than
  reasoning from a silently shortened log as if it were complete.
"""

from __future__ import annotations

# Codex splits its retention budget evenly between the head and the tail.
_HEAD_SHARE = 0.5

# Roughly four characters per token, matching codex_utils_string's estimate.
_CHARS_PER_TOKEN = 4


def approximate_token_count(text: str) -> int:
    return (len(text) + _CHARS_PER_TOKEN - 1) // _CHARS_PER_TOKEN


def omission_marker(omitted_chars: int) -> str:
    return f"... {omitted_chars} characters omitted ..."


def truncate_middle(text: str, budget_chars: int) -> str:
    """Keep the head and tail of ``text``, dropping the middle."""

    if budget_chars <= 0:
        return ""
    if len(text) <= budget_chars:
        return text
    marker_allowance = len(omission_marker(len(text)))
    usable = max(budget_chars - marker_allowance, 0)
    if usable == 0:
        return omission_marker(len(text))
    head_budget = int(usable * _HEAD_SHARE)
    tail_budget = usable - head_budget
    head = text[:head_budget]
    tail = text[len(text) - tail_budget :] if tail_budget else ""
    # Prefer cutting on line boundaries so neither side ends mid-token.
    newline = head.rfind("\n")
    if newline > 0:
        head = head[: newline + 1]
    newline = tail.find("\n")
    if 0 <= newline < len(tail) - 1:
        tail = tail[newline + 1 :]
    omitted = len(text) - len(head) - len(tail)
    return f"{head}{omission_marker(omitted)}\n{tail}"


def bounded_output(text: str, budget_chars: int) -> str:
    """Truncate ``text`` and, when shortened, say so with the original size."""

    if len(text) <= budget_chars:
        return text
    return (
        f"Warning: truncated output (original token count: "
        f"{approximate_token_count(text)})\n"
        f"Total output lines: {text.count(chr(10)) + 1}\n\n"
        f"{truncate_middle(text, budget_chars)}"
    )


__all__ = [
    "approximate_token_count",
    "bounded_output",
    "omission_marker",
    "truncate_middle",
]
