"""From when to look for what moved a record that was held while checks passed.

A held record counts as it was accepted whatever happens to it, so what moves
it only shows once the hold ends, by when every passing check has moved the
accepted snapshot past the cause. Each snapshot therefore keeps, for every
record held when it was taken, the moment the search had before the hold.
"""

from __future__ import annotations

from typing import Any

# Above this many held records of one kind the snapshot keeps one moment for all
# of them, the earliest, so it stays small. It then covers the whole kind.
MOST_HELD = 500
_WHOLE_KIND = "*"


def start_of(snapshot: dict[str, Any], rid: str) -> str:
    """From when this record can have moved unseen, given the snapshot compared with."""
    kept = snapshot.get("held_from") or {}
    return str(kept.get(rid) or kept.get(_WHOLE_KIND) or snapshot["as_of"])


def held_from(accepted: dict[str, Any] | None, held: set[str]) -> dict[str, str]:
    """What the next snapshot keeps, given the accepted one and what is held now."""
    if accepted is None or not held:
        return {}
    if len(held) > MOST_HELD:
        return {_WHOLE_KIND: min(start_of(accepted, rid) for rid in held)}
    return {rid: start_of(accepted, rid) for rid in sorted(held)}


__all__ = ["MOST_HELD", "held_from", "start_of"]
