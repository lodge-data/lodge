"""Capacity and time-window validation for governed summary reads."""

from fastapi import HTTPException

from backend.api.ontology.entity_batch_models import (
    MAX_SUMMARY_BATCH,
    MAX_SUMMARY_CELLS,
    SnapshotBatchRequest,
)
from backend.modules.ontology.timeseries.summary import HistorySummaryRequest


def validate_summary_request(body: SnapshotBatchRequest) -> HistorySummaryRequest | None:
    summary = body.history_summary
    if not body.include_snapshot and summary is None:
        raise HTTPException(status_code=422, detail="include_snapshot=false requires a summary.")
    if summary is None:
        return None
    if body.include_history or (body.cohort is None and len(body.entity_ids) > MAX_SUMMARY_BATCH):
        raise HTTPException(
            status_code=422,
            detail=(
                f"Summaries accept up to {MAX_SUMMARY_BATCH} entities "
                "and cannot include raw history."
            ),
        )
    if not body.property_names or len(body.property_names) > 64:
        raise HTTPException(status_code=422, detail="Summaries require 1-64 property_names.")
    summary_cells = len(body.entity_ids) * len(body.property_names) * max(1, len(summary.windows))
    if body.cohort is None and summary_cells > MAX_SUMMARY_CELLS:
        raise HTTPException(
            status_code=422,
            detail=(
                f"Summary response exceeds the {MAX_SUMMARY_CELLS} cell budget; "
                "reduce entities, properties, or windows."
            ),
        )
    if not {summary.anchor_property, *summary.group_by}.issubset(body.property_names):
        raise HTTPException(
            status_code=422, detail="Summary anchor and group properties must be requested."
        )
    transitions = summary.transitions
    if transitions is not None:
        if body.cohort is None:
            raise HTTPException(status_code=422, detail="Transitions require a cohort read.")
        missing = sorted(transitions.read_properties().difference(body.property_names))
        if missing:
            raise HTTPException(
                status_code=422,
                detail="Transition properties must be requested: " + ", ".join(missing),
            )
    dates = [summary.start, summary.end] + [
        value for window in summary.windows for value in (window.start, window.end)
    ]
    if any(value.tzinfo is None for value in dates):
        raise HTTPException(status_code=422, detail="Summary dates must include a timezone.")
    invalid_window = any(
        window.start < summary.start
        or window.end > summary.end
        or not 0 <= (window.end - window.start).total_seconds() <= 366 * 86400
        for window in summary.windows
    )
    ordered_windows = sorted(summary.windows, key=lambda window: window.start)
    overlapping_windows = any(
        current.start <= previous.end
        for previous, current in zip(ordered_windows, ordered_windows[1:], strict=False)
    )
    maximum_span = (366 * max(1, len(summary.windows))) * 86400
    if (
        not 0 <= (summary.end - summary.start).total_seconds() <= maximum_span
        or invalid_window
        or overlapping_windows
    ):
        raise HTTPException(
            status_code=422,
            detail=(
                "Summary envelope must be ordered and each requested window must be "
                "inside it, non-overlapping, and no longer than 366 days."
            ),
        )
    return summary


__all__ = ["validate_summary_request"]
