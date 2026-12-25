"""How long an object has sat in its state, as a band rather than a number.

``ontology_object_states.state_entered_at`` is the dwell index. The obvious
thing to do with it is send the elapsed seconds to the client and let the map
scale something by it. This module exists to not do that, for two reasons.

The first is the project's standing rule: a curation surface shows CATEGORIES,
never a magnitude dressed as precision. "Nine hours" invites an operator to
compare nine against seven, and the underlying timestamp does not support that
comparison -- it is when Lodge last wrote a transition, which moves with
re-materializations and backfills.

The second is that the number means nothing without the state. Three days in
``in_transit`` is a shipment behaving exactly as intended. Three days in
``quarantined`` is the reason somebody bought the product. A single global
scale would paint those the same, so the thresholds are declared PER STATE on
the entity type, next to the state's own colour and icon, and a type that
declares none falls back to the defaults below.

The bands are ordered, and the order is the whole vocabulary: ``fresh`` just
happened, ``steady`` is normal occupancy, ``stale`` has outlived expectation,
``stuck`` is not moving on its own. Nothing downstream may re-derive a
duration from a band -- the band is the claim.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Mapping

# Ordered weakest to strongest. The renderer reads the ORDER (a rim gets
# heavier and warmer along it), so a band inserted in the middle changes what
# every map already drawn means -- append, or restate all four deliberately.
DWELL_BANDS: tuple[str, ...] = ("fresh", "steady", "stale", "stuck")

DWELL_BAND_FRESH = "fresh"
DWELL_BAND_STEADY = "steady"
DWELL_BAND_STALE = "stale"
DWELL_BAND_STUCK = "stuck"

# Lower edge of each band, in seconds since ``state_entered_at``. Below the
# first edge is ``fresh``. Chosen as a day / a week / a month because those are
# the units an operator already reasons in about a facility, not because the
# data has anything to say about them -- which is exactly why a type is
# expected to override them.
DEFAULT_DWELL_THRESHOLDS_SECONDS: Mapping[str, int] = {
    DWELL_BAND_STEADY: 86_400,
    DWELL_BAND_STALE: 604_800,
    DWELL_BAND_STUCK: 2_592_000,
}

# The keys a per-state override may carry. ``fresh`` is deliberately absent:
# it is the band below the first edge, so giving it an edge of its own would
# be two ways to say the same thing and a chance for them to disagree.
DWELL_THRESHOLD_KEYS: frozenset[str] = frozenset(DEFAULT_DWELL_THRESHOLDS_SECONDS)


def dwell_thresholds_for_state(
    config: Mapping[str, Any] | None,
    state: str,
) -> Mapping[str, int]:
    """The thresholds declared for ``state``, or the defaults.

    Reads the type's ``operational_config`` rather than taking a pre-dug
    mapping, so there is one place that knows where a threshold lives.
    """

    if not isinstance(config, Mapping):
        return DEFAULT_DWELL_THRESHOLDS_SECONDS
    states = config.get("states")
    if not isinstance(states, list):
        return DEFAULT_DWELL_THRESHOLDS_SECONDS
    for raw in states:
        if not isinstance(raw, Mapping) or raw.get("name") != state:
            continue
        declared = raw.get("dwell_thresholds")
        if not isinstance(declared, Mapping):
            return DEFAULT_DWELL_THRESHOLDS_SECONDS
        merged = dict(DEFAULT_DWELL_THRESHOLDS_SECONDS)
        for key in DWELL_THRESHOLD_KEYS:
            value = declared.get(key)
            if isinstance(value, int) and not isinstance(value, bool) and value >= 0:
                merged[key] = value
        return merged
    return DEFAULT_DWELL_THRESHOLDS_SECONDS


def dwell_band(
    state_entered_at: datetime | None,
    now: datetime,
    thresholds: Mapping[str, int] | None = None,
) -> str:
    """Which band ``state_entered_at`` falls in as of ``now``.

    A missing or future timestamp reads as ``fresh``. Future is not an error
    worth surfacing on a map: clock skew between a worker and the reader puts
    a just-written transition a few seconds ahead, and "this just happened" is
    the honest reading of that.

    ``now`` is passed in rather than read here so the caller stamps one instant
    for a whole batch. Read per row, a 50,000-entity response could place two
    identical objects in different bands because the clock moved between them.
    """

    if state_entered_at is None:
        return DWELL_BAND_FRESH
    edges = thresholds or DEFAULT_DWELL_THRESHOLDS_SECONDS
    entered = state_entered_at
    if entered.tzinfo is None:
        # A naive timestamp is UTC here: the column is timestamptz and only
        # loses its offset by passing through something that dropped it.
        entered = entered.replace(tzinfo=timezone.utc)
    elapsed = (now - entered).total_seconds()
    if elapsed <= 0:
        return DWELL_BAND_FRESH
    band = DWELL_BAND_FRESH
    # Walked in order so a type that declares a non-monotonic set of edges
    # still yields the strongest band it actually crossed, rather than
    # whichever edge happened to be tested last.
    for candidate in (DWELL_BAND_STEADY, DWELL_BAND_STALE, DWELL_BAND_STUCK):
        edge = edges.get(candidate)
        if isinstance(edge, int) and not isinstance(edge, bool) and elapsed >= edge:
            band = candidate
    return band


__all__ = [
    "DEFAULT_DWELL_THRESHOLDS_SECONDS",
    "DWELL_BANDS",
    "DWELL_BAND_FRESH",
    "DWELL_BAND_STALE",
    "DWELL_BAND_STEADY",
    "DWELL_BAND_STUCK",
    "DWELL_THRESHOLD_KEYS",
    "dwell_band",
    "dwell_thresholds_for_state",
]
