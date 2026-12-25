"""Overlay text for the captured clip. Every string comes from an event; nothing is typed in.

`format_event` turns one factory event into a log line (or None when the event is too routine to
show). `draw` paints the clock, machine status, WIP counts and the latest lines onto a frame.
"""

from __future__ import annotations

from typing import Any

from PIL import Image, ImageDraw, ImageFont

# The landing's dark tokens (landing-theme.css): paper, ink, ink-2, hairline.
PAPER = (11, 15, 19)
INK = (232, 238, 235)
INK_2 = (152, 166, 176)
STATE_COLORS = {
    "RUN": (92, 205, 140),
    "IDLE": (226, 183, 70),
    "SETUP": (98, 160, 224),
    "DOWN": (232, 96, 84),
}
LOG_COLORS = {
    "alert": (232, 96, 84),
    "good": (92, 205, 140),
    "agent": (110, 170, 240),
    "info": INK_2,
}
SANS = (
    "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
    "LiberationSans-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    "DejaVuSans.ttf",
)
MONO = (
    "/usr/share/fonts/truetype/liberation/LiberationMono-Regular.ttf",
    "LiberationMono-Regular.ttf",
    "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf",
    "DejaVuSansMono.ttf",
)
LINE_HOLD_S = 6.0  # video seconds a line stays fully visible
LINE_FADE_S = 3.0
MAX_LINES = 4


def format_event(ev: Any) -> tuple[str, str] | None:
    """(style, text) for the events a viewer should see."""
    d = ev.data
    if ev.kind == "breakdown":
        return "alert", f"{ev.device} DOWN: {d['cause'].replace('_', ' ')}"
    if ev.kind == "repaired":
        return "good", f"{ev.device} repaired after {d['downtime_s'] / 60:.0f} min"
    if ev.kind == "inspection_result":
        if d["result"] == "PASS":
            return "info", f"CMM {d['unit']} PASS ({d['deviation_mm']:+.3f} mm)"
        return "alert", (f"CMM {d['unit']} FAIL {d['deviation_mm']:+.3f} mm: {d['disposition']}")
    if ev.kind == "agent_action":
        verb = {
            "expedite": "expedite",
            "move_job": "move job",
            "resequence": "resequence",
            "schedule_maintenance": "schedule maintenance",
        }.get(d["action"], d["action"])
        target = " ".join(str(v) for v in d["args"].values() if isinstance(v, (str, int)))
        outcome = "" if d["ok"] else " (refused)"
        why = f": {d['reason']}" if d.get("reason") else ""
        return "agent", f"AGENT {d['actor']} {verb} {target}{outcome}{why}"
    if ev.kind == "wo_completed":
        return "good", f"{d['wo']} complete, {'on time' if d['on_time'] else 'LATE'}"
    if ev.kind == "wo_late":
        return "alert", f"{d['wo']} past due, {d['remaining']} parts left"
    if ev.kind == "wo_released":
        return "info", f"{d['wo']} released: {d['qty']} x {d['label']}"
    if ev.kind == "tool_changed":
        return "info", f"{ev.device} tool change T{d['tool_no']}"
    if ev.kind == "maintenance_started":
        return "info", f"{ev.device} planned maintenance"
    if ev.kind == "wo_priority_changed":
        return "agent", f"{d['wo']} priority raised"
    return None


class Hud:
    """Panels in the landing's dark style. `mode` is full, minimal (clock and event lines only) or
    off (clean frames for film)."""

    def __init__(self, width: int, height: int, mode: str = "full"):
        self.w, self.h, self.mode = width, height, mode
        self.log: list[tuple[str, str, float]] = []
        self.state: dict[str, tuple[str, str]] = {}
        self.now = 0.0
        s = height / 1080.0
        self.scale = s
        self.f_clock = _font(MONO, int(21 * s))
        self.f_label = _font(SANS, int(11.5 * s))
        self.f_mono = _font(MONO, int(14 * s))
        self.f_line = _font(SANS, int(15.5 * s))

    def apply(self, ev: Any) -> None:
        if ev.kind == "machine_state" and ev.device:
            self.state[ev.device] = (ev.data["state"], ev.data["reason"])
        shown = format_event(ev)
        if shown:
            self.log.append((shown[0], shown[1], self.now))
            del self.log[: -MAX_LINES * 3]

    def clear(self) -> None:
        self.log.clear()

    def _panel(self, d: ImageDraw.ImageDraw, box, alpha: int = 205) -> None:
        d.rounded_rectangle(
            box, int(6 * self.scale), fill=(*PAPER, alpha), outline=(*INK, 34), width=1
        )

    def draw(
        self,
        image: Image.Image,
        clock: str,
        speed: float,
        counts: dict[str, int],
        wip_names: list[str],
        video_t: float | None = None,
    ) -> Image.Image:
        if video_t is not None:
            self.now = video_t
        if self.mode == "off":
            return image
        canvas = image.convert("RGBA")
        layer = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        s, pad = self.scale, int(20 * self.scale)
        w = int(256 * s)
        self._panel(d, (pad, pad, pad + w, pad + int(58 * s)))
        d.text((pad + 12 * s, pad + 8 * s), "PLANT CLOCK", font=self.f_label, fill=(*INK_2, 255))
        d.text((pad + 12 * s, pad + 23 * s), clock, font=self.f_clock, fill=(*INK, 255))
        d.text(
            (pad + w - 12 * s, pad + 9 * s),
            f"x{speed:g}",
            font=self.f_label,
            fill=(*INK_2, 255),
            anchor="ra",
        )
        if self.mode == "full":
            bottom = self._machines(d, canvas.size[0] - pad)
            self._wip(d, canvas.size[0] - pad, bottom + int(8 * s), counts, wip_names)
        self._lines(d, pad)
        return Image.alpha_composite(canvas, layer).convert("RGB")

    def _machines(self, d: ImageDraw.ImageDraw, right: int) -> int:
        s, pad = self.scale, int(20 * self.scale)
        rows = sorted(self.state.items())
        box_w, row_h = int(206 * s), int(21 * s)
        x0, y0 = right - box_w, pad
        height = int(26 * s) + row_h * len(rows)
        self._panel(d, (x0, y0, x0 + box_w, y0 + height))
        d.text((x0 + 12 * s, y0 + 8 * s), "MACHINES", font=self.f_label, fill=(*INK_2, 255))
        for i, (name, (state, reason)) in enumerate(rows):
            y = y0 + 26 * s + i * row_h
            r = int(4 * s)
            cy = y + row_h / 2 - 2 * s
            color = STATE_COLORS.get(state, INK_2)
            d.ellipse((x0 + 12 * s, cy - r, x0 + 12 * s + 2 * r, cy + r), fill=(*color, 255))
            d.text((x0 + 28 * s, y), name, font=self.f_mono, fill=(*INK, 255))
            word = "BREAKDOWN" if reason == "breakdown" else state
            d.text(
                (x0 + box_w - 12 * s, y), word, font=self.f_mono, fill=(*color, 255), anchor="ra"
            )
        return y0 + height

    def _wip(self, d, right: int, top: int, counts: dict[str, int], names: list[str]) -> None:
        s = self.scale
        box_w, row_h = int(206 * s), int(19 * s)
        x0 = right - box_w
        self._panel(d, (x0, top, x0 + box_w, top + int(26 * s) + row_h * len(names)))
        d.text(
            (x0 + 12 * s, top + 8 * s), "PARTS BY LOCATION", font=self.f_label, fill=(*INK_2, 255)
        )
        for i, name in enumerate(names):
            y = top + 26 * s + i * row_h
            d.text(
                (x0 + 12 * s, y),
                name.replace("WIP:", "wip ").lower(),
                font=self.f_mono,
                fill=(*INK_2, 255),
            )
            d.text(
                (x0 + box_w - 12 * s, y),
                str(counts.get(name, 0)),
                font=self.f_mono,
                fill=(*INK, 255),
                anchor="ra",
            )

    def _lines(self, d: ImageDraw.ImageDraw, pad: int) -> None:
        s = self.scale
        shown = []
        for style, text, born in self.log:
            age = self.now - born
            if age < LINE_HOLD_S + LINE_FADE_S:
                fade = 1.0 if age < LINE_HOLD_S else 1.0 - (age - LINE_HOLD_S) / LINE_FADE_S
                shown.append((style, text, fade))
        shown = shown[-MAX_LINES:]
        row_h = int(30 * s)
        y = self.h - pad - row_h * len(shown)
        for style, text, fade in shown:
            width = d.textlength(text, font=self.f_line) + 34 * s
            a = int(255 * fade)
            d.rounded_rectangle(
                (pad, y, pad + width, y + row_h - 5 * s),
                int(5 * s),
                fill=(*PAPER, int(205 * fade)),
                outline=(*INK, int(34 * fade)),
            )
            d.rectangle(
                (pad, y + 3 * s, pad + 3 * s, y + row_h - 8 * s), fill=(*LOG_COLORS[style], a)
            )
            d.text((pad + 16 * s, y + 4.5 * s), text, font=self.f_line, fill=(*INK, a))
            y += row_h


def _font(paths: tuple[str, ...], size: int) -> Any:
    for path in paths:
        try:
            return ImageFont.truetype(path, size)
        except OSError:
            continue
    return ImageFont.load_default(size=size)
