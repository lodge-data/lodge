"""Shape, merge and summary rules for real-user timing aggregates.

Pure functions, no storage. ``runtime_timings`` persists what these accept.
Privacy is a property of the shape: the payload carries route templates,
counts, byte totals and fixed-width latency histograms, has no field that
could hold a request body, query value, entity id, user id or token, and
``normalize_payload`` rejects any key it does not know.
"""

from __future__ import annotations

import re
from typing import Any

# Upper bounds, in milliseconds, of the latency histogram buckets. The final
# bucket is everything above the last bound. The browser host uses the same
# list (frontend appTimingHistogram.ts); a test pins the two together.
HISTOGRAM_BOUNDS_MS = (5, 10, 20, 40, 80, 160, 320, 640, 1280, 2560, 5120, 10240, 20480, 40960)
HISTOGRAM_LEN = len(HISTOGRAM_BOUNDS_MS) + 1

MAX_ROUTES = 64
MAX_SCREENS = 24
MAX_LAST_MARKS = 20
MAX_NAME_CHARS = 48
MAX_ROUTE_CHARS = 128
# One stored bucket, and the whole hash for one workspace and branch. Writes
# that would pass either are skipped.
MAX_BUCKET_BYTES = 12 * 1024
MAX_WORKSPACE_BYTES = 768 * 1024
# A single report. The caps above bound it far below this; it is the backstop.
MAX_PAYLOAD_BYTES = 48 * 1024
MAX_COUNTER = 2**31 - 1
MAX_MS = 24 * 60 * 60 * 1000

_ROUTE_PATTERN = re.compile(r"^(?:GET|POST|PATCH) /[a-z0-9:/_-]*$|^RPC [A-Za-z]{1,32}$")
_NAME_PATTERN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9 _.:/-]*$")
_IDENTIFIER_PATTERN = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}|[0-9]{8,}"
)

_ROUTE_COUNTERS = ("count", "errors", "throttled", "retried", "bytes", "server_count")
_ROUTE_MAXES = ("wall_max_ms", "server_max_ms")
_VITAL_KEYS = ("first_render", "app_start")


class TimingPayloadError(ValueError):
    """The report is not a timing aggregate this server accepts."""


def _counter(value: Any) -> int:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise TimingPayloadError("timing counters must be numbers")
    number = int(value)
    if number < 0:
        raise TimingPayloadError("timing counters cannot be negative")
    return min(number, MAX_COUNTER)


def _milliseconds(value: Any) -> int:
    return min(_counter(value), MAX_MS)


def _histogram(value: Any) -> list[int]:
    if not isinstance(value, list) or len(value) != HISTOGRAM_LEN:
        raise TimingPayloadError("a latency histogram must have the fixed bucket count")
    return [_counter(item) for item in value]


def _expect_object(value: Any, allowed: set[str], what: str) -> dict[str, Any]:
    if not isinstance(value, dict):
        raise TimingPayloadError(f"{what} must be an object")
    unknown = set(value) - allowed
    if unknown:
        raise TimingPayloadError(f"{what} has unknown fields")
    return value


def _route(raw: Any) -> dict[str, Any]:
    allowed = {"wall_ms", "server_ms", *_ROUTE_COUNTERS, *_ROUTE_MAXES}
    item = _expect_object(raw, allowed, "a route aggregate")
    route: dict[str, Any] = {name: _counter(item.get(name, 0)) for name in _ROUTE_COUNTERS}
    for name in _ROUTE_MAXES:
        route[name] = _milliseconds(item.get(name, 0))
    route["wall_ms"] = _histogram(item.get("wall_ms", [0] * HISTOGRAM_LEN))
    route["server_ms"] = _histogram(item.get("server_ms", [0] * HISTOGRAM_LEN))
    return route


def _timed(raw: Any, what: str) -> dict[str, Any]:
    item = _expect_object(raw, {"count", "max_ms", "hist"}, what)
    return {
        "count": _counter(item.get("count", 0)),
        "max_ms": _milliseconds(item.get("max_ms", 0)),
        "hist": _histogram(item.get("hist", [0] * HISTOGRAM_LEN)),
    }


def _name_ok(name: Any) -> bool:
    return (
        isinstance(name, str)
        and 0 < len(name) <= MAX_NAME_CHARS
        and _NAME_PATTERN.match(name) is not None
        and _IDENTIFIER_PATTERN.search(name) is None
    )


def normalize_payload(payload: Any) -> dict[str, Any]:
    """Validate a browser-supplied aggregate into the stored shape.

    Everything is checked rather than trimmed: an unknown key, a malformed
    route template, or a screen name that contains an identifier rejects the
    whole report, so a bug in a host cannot quietly start sending something it
    should not.
    """

    top = _expect_object(payload, {"reports", "routes", "screens", "vitals"}, "the report")
    routes_in = top.get("routes", {})
    screens_in = top.get("screens", {})
    vitals_in = top.get("vitals", {})
    for value, what in ((routes_in, "routes"), (screens_in, "screens"), (vitals_in, "vitals")):
        if not isinstance(value, dict):
            raise TimingPayloadError(f"{what} must be an object")
    if len(routes_in) > MAX_ROUTES or len(screens_in) > MAX_SCREENS:
        raise TimingPayloadError("the report names too many routes or screens")

    routes: dict[str, Any] = {}
    for name, raw in routes_in.items():
        if (
            not isinstance(name, str)
            or len(name) > MAX_ROUTE_CHARS
            or _ROUTE_PATTERN.match(name) is None
            or _IDENTIFIER_PATTERN.search(name) is not None
        ):
            raise TimingPayloadError("a route is not a path template")
        routes[name] = _route(raw)

    screens: dict[str, Any] = {}
    for name, raw in screens_in.items():
        if not _name_ok(name):
            raise TimingPayloadError("a screen name is not a plain label")
        item = _expect_object(raw, {"count", "max_ms", "hist", "last"}, "a screen aggregate")
        screen = _timed({k: item.get(k) for k in ("count", "max_ms", "hist")}, "a screen")
        last = item.get("last", [])
        if not isinstance(last, list) or len(last) > MAX_LAST_MARKS:
            raise TimingPayloadError("a screen lists too many recent durations")
        screen["last"] = [_milliseconds(entry) for entry in last]
        screens[name] = screen

    vitals_item = _expect_object(
        vitals_in, {*_VITAL_KEYS, "long_task_ms", "long_task_count"}, "vitals"
    )
    vitals: dict[str, Any] = {
        "long_task_ms": _counter(vitals_item.get("long_task_ms", 0)),
        "long_task_count": _counter(vitals_item.get("long_task_count", 0)),
    }
    for name in _VITAL_KEYS:
        if name in vitals_item:
            vitals[name] = _timed(vitals_item[name], name)

    return {
        "reports": min(_counter(top.get("reports", 1)), 1_000),
        "routes": routes,
        "screens": screens,
        "vitals": vitals,
    }


def _add_histogram(into: list[int], other: list[int]) -> None:
    for index, value in enumerate(other):
        into[index] = min(into[index] + value, MAX_COUNTER)


def _merge_timed(into: dict[str, Any], other: dict[str, Any]) -> None:
    into["count"] = min(into["count"] + other["count"], MAX_COUNTER)
    into["max_ms"] = max(into["max_ms"], other["max_ms"])
    _add_histogram(into["hist"], other["hist"])


def merge_into(bucket: dict[str, Any], report: dict[str, Any]) -> bool:
    """Fold a normalized report into a stored bucket, in place.

    Returns False without changing the bucket when the merge would add a route
    or screen past the caps, so the caller can skip the sample rather than
    store a partial one.
    """

    routes = bucket.setdefault("routes", {})
    screens = bucket.setdefault("screens", {})
    new_routes = [name for name in report["routes"] if name not in routes]
    new_screens = [name for name in report["screens"] if name not in screens]
    if len(routes) + len(new_routes) > MAX_ROUTES or len(screens) + len(new_screens) > MAX_SCREENS:
        return False

    bucket["reports"] = min(bucket.get("reports", 0) + report["reports"], MAX_COUNTER)
    for name, route in report["routes"].items():
        target = routes.setdefault(
            name,
            {
                **dict.fromkeys((*_ROUTE_COUNTERS, *_ROUTE_MAXES), 0),
                "wall_ms": [0] * HISTOGRAM_LEN,
                "server_ms": [0] * HISTOGRAM_LEN,
            },
        )
        for counter in _ROUTE_COUNTERS:
            target[counter] = min(target[counter] + route[counter], MAX_COUNTER)
        for maximum in _ROUTE_MAXES:
            target[maximum] = max(target[maximum], route[maximum])
        _add_histogram(target["wall_ms"], route["wall_ms"])
        _add_histogram(target["server_ms"], route["server_ms"])

    for name, screen in report["screens"].items():
        target = screens.setdefault(name, {"count": 0, "max_ms": 0, "hist": [0] * HISTOGRAM_LEN})
        _merge_timed(target, screen)

    vitals = bucket.setdefault("vitals", {"long_task_ms": 0, "long_task_count": 0})
    for counter in ("long_task_ms", "long_task_count"):
        vitals[counter] = min(vitals[counter] + report["vitals"][counter], MAX_COUNTER)
    for name in _VITAL_KEYS:
        if name in report["vitals"]:
            _merge_timed(
                vitals.setdefault(name, {"count": 0, "max_ms": 0, "hist": [0] * HISTOGRAM_LEN}),
                report["vitals"][name],
            )
    return True


def merge_marks(stored: dict[str, list[int]], report: dict[str, Any]) -> dict[str, list[int]]:
    """Keep the last few durations of each screen, newest last."""

    merged = {name: list(values) for name, values in stored.items()}
    for name, screen in report["screens"].items():
        if name not in merged and len(merged) >= MAX_SCREENS:
            continue
        merged[name] = (merged.get(name, []) + screen["last"])[-MAX_LAST_MARKS:]
    return merged


def percentile(histogram: list[int], quantile: float, maximum: int) -> int | None:
    """The upper bound of the bucket holding the quantile, never above the max.

    A histogram cannot say where inside a bucket a value fell, so the answer
    is an upper bound of at most one bucket width above the true value.
    """

    total = sum(histogram)
    if total == 0:
        return None
    target = quantile * total
    seen = 0
    for index, count in enumerate(histogram):
        seen += count
        if seen >= target:
            if index >= len(HISTOGRAM_BOUNDS_MS):
                return maximum
            return min(HISTOGRAM_BOUNDS_MS[index], maximum)
    return maximum


def _summarize_timed(item: dict[str, Any]) -> dict[str, Any]:
    return {
        "count": item["count"],
        "p50_ms": percentile(item["hist"], 0.5, item["max_ms"]),
        "p95_ms": percentile(item["hist"], 0.95, item["max_ms"]),
        "max_ms": item["max_ms"],
    }


def summarize(buckets: list[dict[str, Any]], marks: dict[str, list[int]]) -> dict[str, Any]:
    """Collapse buckets into per-route, per-screen, and vitals summaries."""

    combined: dict[str, Any] = {}
    for bucket in buckets:
        merge_into(combined, _as_report(bucket))
    routes = []
    for name, route in combined.get("routes", {}).items():
        routes.append(
            {
                "route": name,
                "count": route["count"],
                "errors": route["errors"],
                "throttled": route["throttled"],
                "retried": route["retried"],
                "bytes": route["bytes"],
                "wall_p50_ms": percentile(route["wall_ms"], 0.5, route["wall_max_ms"]),
                "wall_p95_ms": percentile(route["wall_ms"], 0.95, route["wall_max_ms"]),
                "wall_max_ms": route["wall_max_ms"],
                "server_count": route["server_count"],
                "server_p50_ms": percentile(route["server_ms"], 0.5, route["server_max_ms"]),
                "server_p95_ms": percentile(route["server_ms"], 0.95, route["server_max_ms"]),
            }
        )
    routes.sort(key=lambda row: (-(row["wall_p95_ms"] or 0), row["route"]))
    screens = [
        {"screen": name, **_summarize_timed(screen), "last_ms": marks.get(name, [])}
        for name, screen in sorted(combined.get("screens", {}).items())
    ]
    vitals_in = combined.get("vitals", {})
    vitals: dict[str, Any] = {
        "long_task_ms": vitals_in.get("long_task_ms", 0),
        "long_task_count": vitals_in.get("long_task_count", 0),
    }
    for name in _VITAL_KEYS:
        if name in vitals_in:
            vitals[name] = _summarize_timed(vitals_in[name])
    return {
        "reports": combined.get("reports", 0),
        "routes": routes,
        "screens": screens,
        "vitals": vitals,
    }


def _as_report(bucket: dict[str, Any]) -> dict[str, Any]:
    """A stored bucket in the shape ``merge_into`` accepts."""

    return {
        "reports": bucket.get("reports", 0),
        "routes": bucket.get("routes", {}),
        "screens": {
            name: {**screen, "last": []} for name, screen in bucket.get("screens", {}).items()
        },
        "vitals": bucket.get("vitals", {"long_task_ms": 0, "long_task_count": 0}),
    }


__all__ = [
    "HISTOGRAM_BOUNDS_MS",
    "HISTOGRAM_LEN",
    "MAX_PAYLOAD_BYTES",
    "TimingPayloadError",
    "merge_into",
    "merge_marks",
    "normalize_payload",
    "percentile",
    "summarize",
]
