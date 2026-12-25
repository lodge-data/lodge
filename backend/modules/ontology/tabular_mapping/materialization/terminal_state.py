"""Explicit terminal result shared by async materialization layers."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass
class MaterializationTerminalState:
    """Terminal state deferred until the worker's fenced commit boundary."""

    status: str | None = None
    error: str | None = None

    def record(self, status: str, error: str | None = None) -> None:
        self.status = status
        self.error = error

    def require(self) -> tuple[str, str | None]:
        if self.status is None:
            raise RuntimeError("materialization completed without a terminal state")
        return self.status, self.error


__all__ = ["MaterializationTerminalState"]
