"""Freshness projection helpers for admin connector previews."""

from __future__ import annotations

from typing import Optional

from backend.api.admin_connector_preview.contracts import (
    FreshnessProjection,
    TriggeredPipeline,
)


def _freshness_projection(
    *,
    sync_interval_minutes: Optional[int],
    triggered_pipelines: list[TriggeredPipeline],
) -> FreshnessProjection:
    warn_minutes: Optional[int] = None
    fail_minutes: Optional[int] = None
    for pipeline in triggered_pipelines:
        policy = pipeline.freshness_policy or {}
        warn_value = policy.get("warn_after_minutes")
        fail_value = policy.get("fail_after_minutes")
        if isinstance(warn_value, int) and (warn_minutes is None or warn_value < warn_minutes):
            warn_minutes = warn_value
        if isinstance(fail_value, int) and (fail_minutes is None or fail_value < fail_minutes):
            fail_minutes = fail_value

    mismatch: Optional[str] = None
    if (
        sync_interval_minutes is not None
        and warn_minutes is not None
        and sync_interval_minutes > warn_minutes
    ):
        mismatch = (
            f"Sync cadence ({sync_interval_minutes}m) is longer than the "
            f"strictest downstream freshness warning threshold ({warn_minutes}m). "
            "Downstream pipelines will report stale data between syncs."
        )
    return FreshnessProjection(
        sync_cadence_minutes=sync_interval_minutes,
        downstream_warn_minutes=warn_minutes,
        downstream_fail_minutes=fail_minutes,
        mismatch_warning=mismatch,
    )
