"""Quota projection helpers for admin connector previews."""

from __future__ import annotations

from typing import Optional

from backend.api.admin_connector_preview.contracts import QuotaProjection

_MINUTES_PER_MONTH = 30 * 24 * 60


def _quota_projection(*, sync_interval_minutes: Optional[int]) -> QuotaProjection:
    if sync_interval_minutes is None or sync_interval_minutes <= 0:
        return QuotaProjection(
            est_syncs_per_month=None,
            notes="Manual sync only -- no scheduled cost.",
        )
    estimate = max(1, _MINUTES_PER_MONTH // sync_interval_minutes)
    return QuotaProjection(
        est_syncs_per_month=estimate,
        notes=(
            f"~{estimate} syncs per 30 days at the configured cadence "
            f"({sync_interval_minutes}m). Per-sync cost depends on the "
            "connector and its current cursor; treat as order-of-magnitude."
        ),
    )
