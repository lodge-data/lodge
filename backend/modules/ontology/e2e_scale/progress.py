"""Progress event helpers for long-running ontology scale verification."""

from __future__ import annotations

from typing import Any, Callable

ScaleProgressCallback = Callable[[dict[str, Any]], None]


def child_progress(
    progress_callback: ScaleProgressCallback | None,
    *,
    parent_stage: str,
) -> ScaleProgressCallback | None:
    if progress_callback is None:
        return None

    def emit(event: dict[str, Any]) -> None:
        progress_callback({"parent_stage": parent_stage, **event})

    return emit


def emit_progress(
    progress_callback: ScaleProgressCallback | None,
    **event: Any,
) -> None:
    if progress_callback is not None:
        progress_callback(event)


__all__ = ["ScaleProgressCallback", "child_progress", "emit_progress"]
