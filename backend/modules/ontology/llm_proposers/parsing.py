"""Provider response parsing for the LLM ontology proposer."""

from __future__ import annotations

import json
import logging
import re
from typing import Any, Optional

logger = logging.getLogger(__name__)

_FENCE_ANYWHERE_RE = re.compile(r"```(?:json)?\s*(\{.+?\})\s*```", re.DOTALL)


def _extract_first_json_object(text: str) -> Optional[str]:
    """Return the first balanced top-level ``{...}`` block in text."""
    depth = 0
    start: Optional[int] = None
    in_string = False
    escaped = False
    for i, ch in enumerate(text):
        if in_string:
            if escaped:
                escaped = False
            elif ch == "\\":
                escaped = True
            elif ch == '"':
                in_string = False
            continue
        if ch == '"':
            in_string = True
            continue
        if ch == "{":
            if depth == 0:
                start = i
            depth += 1
        elif ch == "}":
            if depth == 0:
                continue
            depth -= 1
            if depth == 0 and start is not None:
                return text[start : i + 1]
    return None


def _parse_response_with_reason(
    raw: str,
) -> tuple[Optional[dict[str, Any]], Optional[str]]:
    """Returns ``(parsed_dict, fallback_reason)``."""
    text = raw.strip()
    if not text:
        logger.warning("LLM proposer returned empty response.")
        return None, "LLM returned an empty response."

    candidates: list[str] = [text]
    fence = _FENCE_ANYWHERE_RE.search(text)
    if fence is not None:
        candidates.append(fence.group(1).strip())
    extracted = _extract_first_json_object(text)
    if extracted is not None:
        candidates.append(extracted)

    last_error: Optional[json.JSONDecodeError] = None
    for candidate in candidates:
        try:
            parsed = json.loads(candidate)
        except json.JSONDecodeError as exc:
            last_error = exc
            continue
        if not isinstance(parsed, dict):
            logger.warning(
                "LLM proposer returned non-object JSON; falling back. type=%s",
                type(parsed).__name__,
            )
            return None, f"LLM returned a {type(parsed).__name__}, expected an object."
        return parsed, None

    logger.warning(
        "LLM proposer returned non-JSON content; falling back. error=%s. First 200 chars: %r",
        last_error,
        text[:200],
    )
    return None, "LLM returned non-JSON content."
