"""Runtime diagnostics reported by the browser preview, for the agent to read.

The agent writes source on the server; the app runs in the operator's browser.
Everything that only exists at runtime -- console output, thrown errors, the
compiler's warnings, and what actually rendered -- lived and died in that tab.
The agent saw a status string and a count, so it could not tell a working app
from an unstyled one and reported success either way.

The preview posts a report here after each run and the agent reads it back.
Storage is Redis with a short TTL on purpose: a report describes one run of one
revision, and a stale report is worse than none because the agent would trust
it. Everything is bounded on write, because the payload is browser-supplied.
"""

from __future__ import annotations

import json
import logging
import time
import uuid
from collections.abc import Callable
from typing import Any

import backend.core.clients.redis as redis_client
from backend.core.project_branches.namespace import current_project_branch_namespace
from backend.modules.app_workspaces.output_truncation import bounded_output
from backend.modules.app_workspaces.preview_steps import normalize_step_results
from backend.modules.app_workspaces.runtime_timings import read_timings

logger = logging.getLogger(__name__)

# A report describes the most recent run. Long enough to survive an agent's
# think-and-retry cycle, short enough that yesterday's run is never mistaken
# for today's.
REPORT_TTL_SECONDS = 60 * 60

MAX_CONSOLE_ENTRIES = 200
MAX_ERROR_ENTRIES = 50
MAX_WARNING_ENTRIES = 50
MAX_ELEMENT_ENTRIES = 200
MAX_ENTRY_CHARS = 2_000
MAX_SCREEN_TEXT_CHARS = 8_000
MAX_CONTROLS = 60
# A rendered screenshot as a data URL. Roughly a 700KB PNG at base64 expansion.
MAX_SCREENSHOT_CHARS = 1_000_000
# Text budget: every capped list at its maximum, with headroom for the rest.
MAX_TEXT_CHARS = (MAX_CONSOLE_ENTRIES + MAX_ERROR_ENTRIES + MAX_WARNING_ENTRIES) * (
    MAX_ENTRY_CHARS + 64
) + 64_000
# One stored report. Large enough that the screenshot allowance above is real:
# a cap the screenshot could never fit under would silently drop it from every
# non-trivial page, which is exactly where it earns its keep.
# Embedded maps and networks draw in frames of their own, so each sends its picture.
MAX_PANE_PICTURES = 2
MAX_PANE_PICTURE_CHARS = 400_000
MAX_REPORT_CHARS = (
    MAX_SCREENSHOT_CHARS + MAX_PANE_PICTURES * MAX_PANE_PICTURE_CHARS + MAX_TEXT_CHARS
)

_LEVELS = frozenset({"log", "info", "warn", "error", "debug"})
_STORE_IF_NOT_STALE_SCRIPT = """
local current = redis.call('GET', KEYS[1])
if current then
  local ok, decoded = pcall(cjson.decode, current)
  if ok and type(decoded.revision) == 'number'
     and decoded.revision > tonumber(ARGV[2]) then
    return 0
  end
end
redis.call('SET', KEYS[1], ARGV[1], 'EX', ARGV[3])
return 1
"""


def _key(workspace_id: uuid.UUID) -> str:
    """Namespace the slot per branch.

    An app workspace exists per branch, so two branches editing the same
    workspace would otherwise share one diagnostics slot and each would read
    the other's run as its own.
    """

    return f"lodge:app-workspace:diagnostics:{current_project_branch_namespace()}:{workspace_id}"


def _text(value: Any, limit: int = MAX_ENTRY_CHARS) -> str:
    text = value if isinstance(value, str) else json.dumps(value, default=str)
    return text[:limit]


def _entries(raw: Any, limit: int) -> list[dict[str, str]]:
    if not isinstance(raw, list):
        return []
    entries: list[dict[str, str]] = []
    for item in raw[:limit]:
        if isinstance(item, dict):
            level = str(item.get("level") or "log")
            entries.append(
                {
                    "level": level if level in _LEVELS else "log",
                    "text": _text(item.get("text", "")),
                }
            )
        else:
            entries.append({"level": "log", "text": _text(item)})
    return entries


def _elements(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    elements: list[dict[str, Any]] = []
    for item in raw[:MAX_ELEMENT_ENTRIES]:
        if not isinstance(item, dict):
            continue
        elements.append(
            {
                "tag": _text(item.get("tag", ""), 40),
                "classes": _text(item.get("classes", ""), 200),
                "display": _text(item.get("display", ""), 40),
                "width": item.get("width") if isinstance(item.get("width"), (int, float)) else None,
                "height": (
                    item.get("height") if isinstance(item.get("height"), (int, float)) else None
                ),
                "styled": bool(item.get("styled")),
            }
        )
    return elements


def normalize_report(payload: dict[str, Any], revision: int | None = None) -> dict[str, Any]:
    """Bound a browser-supplied report into what the agent may be shown.

    ``revision`` is stamped by the caller from the workspace row. It must never
    come from the payload: freshness gates whether a report is trusted and
    whether its screenshot reaches the model, so a client that could assert it
    could make a forged report read as current.
    """

    report = {
        "revision": revision,
        "build_status": _text(payload.get("build_status", "unknown"), 40),
        "preview_status": _text(payload.get("preview_status", "unknown"), 40),
        "build_warnings": [
            entry["text"] for entry in _entries(payload.get("build_warnings"), MAX_WARNING_ENTRIES)
        ],
        "build_error": _text(payload["build_error"]) if payload.get("build_error") else None,
        "runtime_errors": [
            entry["text"] for entry in _entries(payload.get("runtime_errors"), MAX_ERROR_ENTRIES)
        ],
        "console": _entries(payload.get("console"), MAX_CONSOLE_ENTRIES),
        "rendered": _rendered(payload.get("rendered")),
        "embedded_networks": _embedded_networks(payload.get("embedded_networks")),
        "steps": normalize_step_results(payload.get("steps")),
        "screenshot": _picture(payload.get("screenshot"), MAX_SCREENSHOT_CHARS),
    }
    return report


def _rendered(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    return {
        "element_count": _count(raw.get("element_count")),
        "unstyled_count": _count(raw.get("unstyled_count")),
        "body_text_sample": _text(raw.get("body_text_sample", ""), MAX_SCREEN_TEXT_CHARS),
        "elements": _elements(raw.get("elements")),
        "controls": _names(raw.get("controls"), MAX_CONTROLS),
        "images": _images(raw.get("images")),
        "data_requests_pending": _count(raw.get("data_requests_pending")),
    }


def _names(raw: Any, limit: int) -> list[str]:
    if not isinstance(raw, list):
        return []
    return [name[:120] for name in raw[:limit] if isinstance(name, str)]


def _images(raw: Any) -> dict[str, Any] | None:
    if not isinstance(raw, dict):
        return None
    return {
        "shown": _count(raw.get("shown")),
        "failed": _count(raw.get("failed")),
        "failed_examples": _names(raw.get("failed_examples"), 5),
    }


def _picture(raw: Any, limit: int) -> str | None:
    if isinstance(raw, str) and raw.startswith("data:image/") and len(raw) <= limit:
        return raw
    return None


def _count(raw: Any) -> int | None:
    # bool is an int subclass; a flag is not a count.
    return raw if isinstance(raw, int) and not isinstance(raw, bool) and raw >= 0 else None


def _showing(raw: Any) -> dict[str, Any] | None:
    """What an embedded map or network says it draws; None when it never loaded."""

    if not isinstance(raw, dict):
        return None
    return {
        "loading": raw.get("loading") is True,
        "node_count": _count(raw.get("nodeCount")),
        "edge_count": _count(raw.get("edgeCount")),
        "hidden_node_count": _count(raw.get("hiddenNodeCount")),
        "total_entities": _count(raw.get("totalEntities")),
        "entity_types": _names(raw.get("entityTypes"), 50),
        "map_mode": _text(raw["mapMode"], 32) if raw.get("mapMode") else None,
    }


def _embedded_networks(raw: Any) -> list[dict[str, Any]]:
    if not isinstance(raw, list):
        return []
    embedded: list[dict[str, Any]] = []
    for index, item in enumerate(raw[:8]):
        if not isinstance(item, dict):
            continue
        rect = item.get("rect")
        if not isinstance(rect, dict):
            rect = {}
        embedded.append(
            {
                "id": _text(item.get("id", ""), 128),
                "workspace_id": _text(item.get("workspaceId", ""), 64) or None,
                "graph_count": (
                    item.get("graphCount")
                    if isinstance(item.get("graphCount"), int) and 0 <= item["graphCount"] <= 4
                    else 0
                ),
                "views": [
                    _text(view, 32) for view in item.get("views", [])[:4] if isinstance(view, str)
                ]
                if isinstance(item.get("views"), list)
                else [],
                "rect": {
                    key: rect.get(key) if isinstance(rect.get(key), (int, float)) else None
                    for key in ("x", "y", "width", "height")
                },
                "showing": _showing(item.get("showing")),
                "text": _text(item.get("text") or "", 1_000),
                "picture": (
                    _picture(item.get("picture"), MAX_PANE_PICTURE_CHARS)
                    if index < MAX_PANE_PICTURES
                    else None
                ),
            }
        )
    return embedded


def store_report(
    workspace_id: uuid.UUID,
    payload: dict[str, Any],
    *,
    revision: int | None = None,
) -> dict[str, Any]:
    """Persist the latest run's report, replacing any earlier one."""

    report = normalize_report(payload, revision=revision)
    encoded = json.dumps(report, default=str)
    if len(encoded) > MAX_REPORT_CHARS:
        # Drop the screenshot first: it is the largest field by far and the
        # textual diagnostics are what the agent reasons over.
        report["screenshot"] = None
        for network in report["embedded_networks"]:
            network["picture"] = None
        encoded = json.dumps(report, default=str)
    if len(encoded) > MAX_REPORT_CHARS:
        report["console"] = report["console"][: MAX_CONSOLE_ENTRIES // 4]
        report["rendered"] = None
        encoded = json.dumps(report, default=str)
    if len(encoded) > MAX_REPORT_CHARS:
        # The per-field caps should make this unreachable; refuse rather than
        # write an unbounded value on the strength of that assumption.
        logger.warning("Discarding oversized preview diagnostics for %s", workspace_id)
        return report
    try:
        client = redis_client.get_redis()
        if revision is None:
            client.set(_key(workspace_id), encoded, ex=REPORT_TTL_SECONDS)
        else:
            client.eval(
                _STORE_IF_NOT_STALE_SCRIPT,
                1,
                _key(workspace_id),
                encoded,
                str(revision),
                str(REPORT_TTL_SECONDS),
            )
    except Exception:  # noqa: BLE001 - diagnostics must never break a preview
        logger.warning("Could not store preview diagnostics for %s", workspace_id, exc_info=True)
    return report


def read_report(workspace_id: uuid.UUID, *, include_timings: bool = True) -> dict[str, Any] | None:
    """Return the newest stored report, or None when nothing has run.

    The report also carries ``timings``: what visitors of the app waited for
    over the last 15 minutes, hour and day (aggregates only, see
    ``runtime_timings``). It is attached to an existing report and never
    creates one, so "no report" keeps meaning "the preview has not run".
    """

    try:
        raw = redis_client.get_redis().get(_key(workspace_id))
    except Exception:  # noqa: BLE001 - a missing cache is not a tool failure
        logger.warning("Could not read preview diagnostics for %s", workspace_id, exc_info=True)
        return None
    if not raw:
        return None
    if isinstance(raw, bytes):
        text = raw.decode("utf-8", errors="replace")
    elif isinstance(raw, str):
        text = raw
    else:
        return None
    try:
        report = json.loads(text)
    except ValueError:
        return None
    if not isinstance(report, dict):
        return None
    if include_timings:
        report["timings"] = read_timings(workspace_id, include_series=False)
    return report


def clear_report(workspace_id: uuid.UUID) -> None:
    """Forget the last run, because another run of the same revision was asked for.

    A report is matched to its request by revision only. Left in place, the
    earlier screen would answer for the one the agent is about to look at.
    """

    try:
        redis_client.get_redis().delete(_key(workspace_id))
    except Exception:  # noqa: BLE001 - diagnostics must never break a preview
        logger.warning("Could not clear preview diagnostics for %s", workspace_id, exc_info=True)


def wait_for_report(
    workspace_id: uuid.UUID,
    *,
    revision: int,
    timeout_seconds: float,
    nothing_coming: Callable[[], bool] | None = None,
) -> dict[str, Any] | None:
    """Wait briefly for browser evidence about an exact saved revision.

    ``nothing_coming`` ends the wait early once no report can arrive, such as
    when no browser has claimed the run, so the caller does not sleep out the
    full timeout for an answer it already has.
    """

    deadline = time.monotonic() + min(max(timeout_seconds, 0), 15)
    while True:
        report = read_report(workspace_id, include_timings=False)
        if report is not None and report.get("revision") == revision:
            return report
        if nothing_coming is not None and nothing_coming():
            return None
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return None
        time.sleep(min(0.25, remaining))


def format_console(report: dict[str, Any], budget_chars: int) -> str:
    """Render console output as a log the model reads, Codex-bounded."""

    lines = [
        f"[{entry.get('level', 'log')}] {entry.get('text', '')}"
        for entry in report.get("console") or []
    ]
    return bounded_output("\n".join(lines), budget_chars)


__all__ = [
    "MAX_CONSOLE_ENTRIES",
    "MAX_REPORT_CHARS",
    "REPORT_TTL_SECONDS",
    "clear_report",
    "format_console",
    "normalize_report",
    "read_report",
    "store_report",
    "wait_for_report",
]
