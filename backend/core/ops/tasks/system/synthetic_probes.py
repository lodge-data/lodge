"""Scheduled synthetic-probe runner.

Walks every registered probe each tick, records a result row,
and dispatches alerts on failure. The runner itself enforces
per-probe timeouts; the dispatcher's only job is to drive the
tick.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.modules.synthetic_probes import run_all_probes
from backend.modules.synthetic_probes.starter import register_starter_probes

logger = logging.getLogger(__name__)


def run_scheduled_synthetic_probes(session: Session) -> None:
    """Idempotently register the starter probes (in case the
    scheduler ticked before the api boot path got there) and
    run every registered probe."""
    register_starter_probes()
    rows = run_all_probes(session)
    failed = sum(1 for r in rows if r.status == "failed")
    if failed:
        logger.info(
            "synthetic probes: %d failed of %d total this tick",
            failed,
            len(rows),
        )
