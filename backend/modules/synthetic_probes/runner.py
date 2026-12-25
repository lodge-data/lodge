"""Probe runner — executes registered probes per tick.

Each tick walks every registered probe, runs it inside a
per-probe timeout, persists the result, and dispatches an alert
on failure. The same fail-open posture as the alert dispatcher: a
probe that raises is recorded as ``failed`` with the exception
type as the error_text, the rest of the probes continue.

Per-probe timeout uses a daemon-thread pattern: a
hung probe doesn't pin the runner because the join times out
even when the underlying call is still in flight; the orphan
thread exits when the call eventually returns or when the
process does.
"""

from __future__ import annotations

import logging
import threading
from datetime import datetime, timezone

from sqlmodel import Session

from backend.models.operations.synthetic_probe_results import (
    STATUS_FAILED,
    STATUS_OK,
    SyntheticProbeResult,
)
from backend.modules.synthetic_probes.registry import (
    ProbeFunc,
    ProbeResult,
    all_probes,
)

logger = logging.getLogger(__name__)

# Per-probe deadline. Probes that exceed this are recorded as
# failed with a "timed out" error_text — the alerting layer
# pages on-call, the orphan thread exits on its own.
_PROBE_TIMEOUT_S = 10


def _run_with_timeout(fn: ProbeFunc, *, timeout_s: int) -> ProbeResult:
    """Execute ``fn`` in a daemon thread with a deadline. Returns
    a synthesized failure ``ProbeResult`` if the deadline
    expires."""
    box: dict[str, ProbeResult | Exception] = {}

    def _runner() -> None:
        try:
            box["result"] = fn()
        except Exception as exc:  # noqa: BLE001
            box["error"] = exc

    thread = threading.Thread(target=_runner, daemon=True)
    thread.start()
    thread.join(timeout=timeout_s)
    if thread.is_alive():
        return ProbeResult(ok=False, error_text=f"probe timed out after {timeout_s}s")
    if "error" in box:
        err = box["error"]
        return ProbeResult(ok=False, error_text=f"probe raised {type(err).__name__}")
    return box["result"]  # type: ignore[return-value]


def run_all_probes(session: Session) -> list[SyntheticProbeResult]:
    """One tick: run every registered probe, persist each
    result, dispatch alerts on failure. Returns the rows
    inserted so callers (tests, ad-hoc runs) can assert on the
    outcome without re-querying."""
    rows: list[SyntheticProbeResult] = []
    for name, fn in all_probes():
        started = datetime.now(timezone.utc)
        result = _run_with_timeout(fn, timeout_s=_PROBE_TIMEOUT_S)
        finished = datetime.now(timezone.utc)
        duration_ms = max(0, int((finished - started).total_seconds() * 1000))
        row = SyntheticProbeResult(
            probe_name=name,
            started_at=started,
            finished_at=finished,
            status=STATUS_OK if result.ok else STATUS_FAILED,
            duration_ms=duration_ms,
            error_text=None if result.ok else result.error_text,
        )
        session.add(row)
        rows.append(row)
    if rows:
        session.commit()
        for row in rows:
            session.refresh(row)
    _dispatch_failures(session, rows)
    return rows


def _dispatch_failures(session: Session, rows: list[SyntheticProbeResult]) -> None:
    """Fan failed probes into the existing alerting service.
    Stable fingerprint per probe name so the suppression window
    collapses persistent failures into one page per incident."""
    failed = [r for r in rows if r.status == STATUS_FAILED]
    if not failed:
        return
    try:
        from backend.models.communications.alert_channels import SEVERITY_CRITICAL
        from backend.modules.alerting import dispatch_alert
        from backend.modules.alerting.http_poster import default_poster
    except Exception:  # noqa: BLE001 — defensive
        logger.exception("failed to load alerting deps; skipping dispatch")
        return

    poster = default_poster()
    for row in failed:
        try:
            dispatch_alert(
                session,
                severity=SEVERITY_CRITICAL,
                title=f"Synthetic probe failure: {row.probe_name}",
                message=(
                    row.error_text or f"Probe {row.probe_name} reported failure with no detail."
                ),
                fingerprint=f"synthetic_probe:{row.probe_name}",
                poster=poster,
                details={
                    "probe_name": row.probe_name,
                    "duration_ms": row.duration_ms,
                    "error_text": row.error_text,
                },
            )
        except Exception:  # noqa: BLE001
            logger.exception("dispatch for probe %s failed", row.probe_name)


__all__ = ["run_all_probes"]
