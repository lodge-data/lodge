"""Timing helpers for identity-resolution decision persistence."""

from __future__ import annotations

from time import perf_counter


def record_decision_stage_timing(
    stage_timings: dict[str, float] | None,
    stage_name: str,
    started_at: float,
) -> None:
    if stage_timings is None:
        return
    stage_timings[f"decision_write.{stage_name}"] = round(
        perf_counter() - started_at,
        6,
    )
