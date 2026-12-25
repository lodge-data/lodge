"""Report and finish per-file connector work without losing terminal status."""

from __future__ import annotations

import logging
from typing import Any, Callable

logger = logging.getLogger(__name__)


class FileProgressReporter:
    def __init__(self, ops: Any, name: str, category: str, result: Any, callback: Callable | None):
        self.ops, self.name, self.category, self.result, self.callback = (
            ops,
            name,
            category,
            result,
            callback,
        )
        self.last: dict[str, Any] | None = None

    def report(self, progress: dict[str, Any]) -> None:
        self.last = dict(progress)
        reason = (
            f"{progress.get('status')}: {progress.get('bytes_completed')} "
            f"of {progress.get('bytes_total')} bytes"
            if progress.get("kind") == "file_transfer"
            else f"Codex visual extraction completed "
            f"{progress.get('pages_completed')} of {progress.get('page_count')} pages"
        )
        try:
            self.ops.log_decision(
                self.name,
                "extracting",
                details={"category": self.category, **progress},
                reasoning=reason,
            )
        except Exception:
            logger.exception("Could not persist file progress audit for %s", self.name)
        if self.callback is not None:
            try:
                self.callback(self.name, progress, self.result)
            except Exception:
                logger.exception("Could not persist file progress for %s", self.name)

    def finish(self, status: str) -> None:
        if self.last is None or self.callback is None:
            return
        try:
            self.callback(self.name, {**self.last, "status": status, "terminal": True}, self.result)
        except Exception:
            logger.exception("Could not finalize file progress for %s", self.name)
