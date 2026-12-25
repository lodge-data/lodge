"""Durable claim state for connector transient retries."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Any

from sqlalchemy import ColumnElement, and_
from sqlmodel import Session, col

from backend.models.connectors.ingestion_jobs import IngestionJob

RETRY_PHASE = "retrying_transient_failure"
CAPACITY_WAIT_PHASE = "waiting_for_capacity"


def retry_phase_clause() -> ColumnElement[bool]:
    """Match retry rows on production ``json`` and new ``jsonb`` schemas."""

    return col(IngestionJob.result_details).op("->>")("phase") == RETRY_PHASE


def claimed_retry_phase_clause() -> ColumnElement[bool]:
    """Match claimed retry rows that may need dead-letter recovery.

    A claim stamps phase ``running``, but the actor's first progress write
    overwrites phase (``listing_source_files``, ``processing_source_files``,
    ...) while the claim token survives in the merged details. Matching on
    ``phase == 'running'`` therefore missed every claimed retry that made
    progress before its worker died — those rows zombied forever (Aug 27
    2026 eonet job). Any phase other than the waiting phase counts as
    claimed; the waiting lane owns ``RETRY_PHASE`` rows.
    """

    details = col(IngestionJob.result_details)
    return and_(
        details.op("->>")("phase").is_distinct_from(RETRY_PHASE),
        details.op("->>")("transient_retry_token").is_not(None),
        details.op("->>")("transient_retry_claimed_at").is_not(None),
    )


def unclaimed_first_dispatch_clause() -> ColumnElement[bool]:
    """Match syncs that never entered the retry lifecycle.

    ``is_distinct_from`` keeps rows whose phase is NULL — a job killed before
    its first progress write.
    """

    details = col(IngestionJob.result_details)
    return and_(
        details.op("->>")("transient_retry_token").is_(None),
        details.op("->>")("phase").is_distinct_from(RETRY_PHASE),
    )


def retry_not_before(*, now: datetime, delay_seconds: float) -> datetime:
    return _as_utc(now) + timedelta(seconds=max(0.0, delay_seconds))


def retry_is_recoverable(
    job: IngestionJob,
    *,
    now: datetime,
    grace_seconds: float,
) -> bool:
    """Return whether a persisted retry has missed its broker pickup window."""

    details = job.result_details
    if (
        job.status != "running"
        or job.connector_id is None
        or not isinstance(details, dict)
        or details.get("phase") != RETRY_PHASE
    ):
        return False
    due_at = _parse_datetime(details.get("transient_retry_not_before"))
    if due_at is None:
        updated_at = job.updated_at
        if updated_at is None:
            return False
        delay_seconds = _float_or_zero(details.get("transient_retry_delay_seconds"))
        due_at = _as_utc(updated_at) + timedelta(seconds=delay_seconds)
    return _as_utc(now) >= due_at + timedelta(seconds=max(0.0, grace_seconds))


def claimed_retry_is_stale(
    job: IngestionJob,
    *,
    now: datetime,
    grace_seconds: float,
) -> bool:
    """Return whether a claimed retry has stopped updating durable progress.

    Accepts any phase except the waiting ``RETRY_PHASE``: progress writes
    overwrite the claim's ``running`` phase while the token survives, and a
    progressed claim whose worker died is exactly the row this predicate
    exists to recover.
    """

    details = job.result_details
    if (
        job.status != "running"
        or job.connector_id is None
        or not isinstance(details, dict)
        or details.get("phase") == RETRY_PHASE
        or not isinstance(details.get("transient_retry_token"), str)
    ):
        return False
    claimed_at = _parse_datetime(details.get("transient_retry_claimed_at"))
    if claimed_at is None:
        return False
    activity_at = max(claimed_at, _as_utc(job.updated_at or claimed_at))
    return _as_utc(now) >= activity_at + timedelta(seconds=max(0.0, grace_seconds))


def rotate_retry_token(job: IngestionJob, *, now: datetime) -> str:
    """Invalidate any old broker message and prepare one recovery dispatch."""

    details = dict(job.result_details or {})
    token = str(uuid.uuid4())
    details.update(
        {
            "phase": RETRY_PHASE,
            "transient_retry_token": token,
            "transient_retry_not_before": _as_utc(now).isoformat(),
            "transient_retry_recovery_attempts": int(
                details.get("transient_retry_recovery_attempts") or 0
            )
            + 1,
            "transient_retry_recovered_at": _as_utc(now).isoformat(),
            "retry_enqueue_failed": False,
        }
    )
    job.result_details = details
    job.updated_at = _as_utc(now)
    return token


def claim_retry_invocation(
    session: Session,
    *,
    job_id: uuid.UUID,
    retry_token: str | None,
    now: datetime | None = None,
) -> bool:
    """Atomically claim one retry message, rejecting stale duplicate messages."""

    job = session.get(IngestionJob, job_id, with_for_update=True)
    if job is None or job.status != "running":
        return False
    details = job.result_details
    if not isinstance(details, dict):
        return False
    expected_token = details.get("transient_retry_token")
    if details.get("phase") == "running":
        if retry_token is None or retry_token != expected_token:
            return False
        next_details = dict(details)
        next_details.update(
            {
                "transient_retry_claimed_at": _as_utc(
                    now or datetime.now(timezone.utc)
                ).isoformat(),
                "transient_retry_redeliveries": int(
                    details.get("transient_retry_redeliveries") or 0
                )
                + 1,
            }
        )
        job.result_details = next_details
        session.add(job)
        session.commit()
        return True
    if details.get("phase") != RETRY_PHASE:
        return False
    if expected_token is not None and retry_token != expected_token:
        return False
    if expected_token is None and retry_token is not None:
        return False
    due_at = _parse_datetime(details.get("transient_retry_not_before"))
    claimed_at = _as_utc(now or datetime.now(timezone.utc))
    if due_at is not None and claimed_at < due_at:
        return False
    next_details = dict(details)
    next_details.update(
        {
            "phase": "running",
            "phase_label": "Syncing connector",
            "transient_retry_claimed_at": claimed_at.isoformat(),
        }
    )
    job.result_details = next_details
    job.updated_at = claimed_at
    session.add(job)
    session.commit()
    return True


def _parse_datetime(value: Any) -> datetime | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        return _as_utc(datetime.fromisoformat(value.replace("Z", "+00:00")))
    except ValueError:
        return None


def _as_utc(value: datetime) -> datetime:
    if value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc)


def _float_or_zero(value: Any) -> float:
    try:
        return float(value or 0)
    except (TypeError, ValueError):
        return 0.0
