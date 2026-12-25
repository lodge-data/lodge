"""Camera direction and playback speed, both chosen from the event stream. Pure Python.

The director cuts to where the plant is reporting something: the cobot while it moves a part, the
machine that just broke down, the CMM on a failed inspection, a wide shot on an agent action. The
speed policy plays routine stretches fast and slows to a watchable pace around those moments.
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Any

from scene.layout import SHOTS, Shot

CUT_SECONDS = 1.2  # video seconds to blend between shots


@dataclass
class Hold:
    shot: str
    until_sim: float
    priority: int


class Director:
    def __init__(
        self,
        idle_cycle: tuple[str, ...] = ("wide", "overview", "benches"),
        idle_video_s: float = 6.0,
        locked: bool = False,
    ):
        self.locked = locked  # a fixed shot: ignore events
        self.idle_cycle, self.idle_video_s = idle_cycle, idle_video_s
        self.hold: Hold | None = None
        self.current = idle_cycle[0]
        self.previous = idle_cycle[0]
        self.blend = 1.0
        self.idle_index = 0
        self.idle_clock = 0.0

    def on_event(self, ev: Any) -> None:
        pick = None if self.locked else self._pick(ev)
        if pick is None:
            return
        shot, hold_s, priority = pick
        if self.hold and self.hold.until_sim > ev.t and self.hold.priority > priority:
            return
        self.hold = Hold(shot, ev.t + hold_s, priority)

    @staticmethod
    def _pick(ev: Any) -> tuple[str, float, int] | None:
        d = ev.data
        if ev.kind == "cobot_action":
            return "robot", d["duration_s"] + 2.0, 2
        if ev.kind == "breakdown":
            shot = {"VMC1": "robot", "VMC2": "vmc2", "LATHE1": "lathe", "CMM1": "cmm"}.get(
                ev.device, "wide"
            )
            return shot, 16.0, 4
        if ev.kind == "inspection_result" and d["result"] == "FAIL":
            return "cmm", 14.0, 3
        if ev.kind == "agent_action":
            return "overview", 14.0, 5
        if ev.kind == "repaired":
            shot = {"VMC1": "robot", "VMC2": "vmc2", "LATHE1": "lathe"}.get(ev.device, "wide")
            return shot, 8.0, 3
        return None

    def update(self, sim_now: float, dt: float) -> tuple[Shot, Shot, float]:
        """(from shot, to shot, blend 0..1) for this frame."""
        if self.hold and sim_now < self.hold.until_sim:
            want = self.hold.shot
        else:
            self.hold = None
            self.idle_clock += dt
            if self.idle_clock > self.idle_video_s:
                self.idle_clock = 0.0
                self.idle_index = (self.idle_index + 1) % len(self.idle_cycle)
            want = self.idle_cycle[self.idle_index]
        if want != self.current:
            self.previous, self.current, self.blend = self.current, want, 0.0
        self.blend = min(1.0, self.blend + dt / CUT_SECONDS)
        return SHOTS[self.previous], SHOTS[self.current], self.blend


def blend_shots(a: Shot, b: Shot, u: float, t: float) -> tuple[tuple, tuple, float]:
    """Eye, target and focal length part-way between shots, with a slow drift so stills breathe."""
    s = u * u * (3.0 - 2.0 * u)
    eye = tuple(x + (y - x) * s for x, y in zip(a.eye, b.eye))
    tgt = tuple(x + (y - x) * s for x, y in zip(a.target, b.target))
    focal = a.focal_mm + (b.focal_mm - a.focal_mm) * s
    drift = (0.25 * math.sin(t * 0.21), 0.15 * math.sin(t * 0.17 + 1.0), 0.08 * math.sin(t * 0.13))
    return tuple(e + d for e, d in zip(eye, drift)), tgt, focal


class SpeedPolicy:
    """Simulated seconds per video second: slow near events, fast otherwise."""

    def __init__(self, slow: float = 3.0, fast: float = 90.0):
        self.slow, self.fast = slow, fast
        self.slow_until = -1.0

    def on_event(self, ev: Any) -> None:
        hold = {
            "cobot_action": ev.data.get("duration_s", 10.0) + 2.0,
            "breakdown": 14.0,
            "repaired": 10.0,
            "agent_action": 14.0,
            "wo_completed": 6.0,
            "inspection_result": 10.0 if ev.data.get("result") == "FAIL" else 0.0,
        }.get(ev.kind)
        if hold:
            self.slow_until = max(self.slow_until, ev.t + hold)

    def speed(self, sim_now: float) -> float:
        return self.slow if sim_now < self.slow_until else self.fast
