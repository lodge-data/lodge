"""Append-only event emission for isolated Isaac task processes."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


class EventWriter:
    def __init__(self, path: Path):
        self.path = path
        self.emit("progress", stage="initializing", detail="Isaac executor process initialized")

    def emit(self, kind: str, **payload: Any) -> None:
        event = {"kind": kind, **payload}
        with self.path.open("a", encoding="utf-8") as output:
            output.write(json.dumps(event, separators=(",", ":")) + "\n")
            output.flush()


__all__ = ["EventWriter"]
