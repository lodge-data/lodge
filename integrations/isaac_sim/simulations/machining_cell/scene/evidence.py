"""Evidence JSONL: what the scene did in response to the factory, and whether the two agree.

One JSON object per line. `scene_event` lines say which event caused which scene change.
`check` lines are periodic comparisons between the model's machine state and what the scene is
showing. `summary` is the last line. Not a preview: the file holds every line the run produced.
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, TextIO

from scene import layout
from scene.state import FrameState

DOOR_TOLERANCE = 0.02


class Evidence:
    def __init__(self, path: Path | None):
        self._fh: TextIO | None = None
        if path is not None:
            path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = path.open("w", encoding="utf-8")
        self.checks = 0
        self.mismatches: list[dict[str, Any]] = []
        self.counters: dict[str, int] = {}

    def record(self, kind: str, /, **fields: Any) -> None:
        self.counters[kind] = self.counters.get(kind, 0) + 1
        if self._fh:
            self._fh.write(json.dumps({"kind": kind, **fields}, separators=(",", ":")) + "\n")

    def check_agreement(self, sim_now: float, frame: FrameState, settle_s: float = 6.0) -> None:
        """Doors must match the model state once the door has had time to move."""
        for mid, look in frame.machines.items():
            if sim_now - look.since < settle_s:
                continue
            self.checks += 1
            want = layout.door_target(look.state, look.reason)
            if mid in layout.MACHINES and abs(look.door - want) > DOOR_TOLERANCE:
                bad = {
                    "t": sim_now,
                    "machine": mid,
                    "state": look.state,
                    "reason": look.reason,
                    "door": round(look.door, 3),
                    "expected": want,
                }
                self.mismatches.append(bad)
                self.record("mismatch", **bad)

    def close(self, extra: dict[str, Any]) -> dict[str, Any]:
        summary = {
            "checks": self.checks,
            "mismatches": len(self.mismatches),
            "counters": self.counters,
            **extra,
        }
        self.record("summary", **summary)
        if self._fh:
            self._fh.close()
        return summary
