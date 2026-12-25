"""Scheduled DR alert dispatcher.

Walks the four DR rules (stale backup, archiver failure,
replication, drill failure), and dispatches an alert per
positive verdict via the existing alerting service.

Suppression-window dedup happens inside ``dispatch_alert`` —
this dispatcher just runs every ``LODGE_SCHEDULED_DR_ALERTS_CRON``
tick and lets the alerting layer filter repeat firings of the
same fingerprint.

A rule that raises (e.g. transient DB error) is logged + the
remaining rules continue. One bad signal cannot wedge the
dispatcher.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.modules.alerting import dispatch_alert
from backend.modules.alerting.http_poster import default_poster
from backend.modules.dr_alerts.rules import (
    check_archiver_failure,
    check_drill_failure,
    check_replication,
    check_stale_backup,
)

logger = logging.getLogger(__name__)


# Source of truth for the rule list — log lines reference each
# rule by its function ``__name__`` so a typo can't drift between
# the dispatcher's string and the rule's identity.
_RULES = (
    check_stale_backup,
    check_archiver_failure,
    check_replication,
    check_drill_failure,
)


def run_dr_alerts(session: Session) -> None:
    """One tick of the DR alert dispatcher.

    Each rule returns ``None`` (healthy) or a :class:`DrAlert`
    that we dispatch via ``alerting.dispatch_alert``. The
    alerting service handles per-channel severity filtering +
    fingerprint-based dedup; this dispatcher's only job is to
    fan out the rules.
    """
    poster = default_poster()
    fired = 0
    for rule in _RULES:
        try:
            verdict = rule(session)
        except Exception:  # noqa: BLE001 — defensive, one bad rule shouldn't wedge the rest
            logger.exception("DR alert rule %s raised; skipping this tick", rule.__name__)
            continue
        if verdict is None:
            continue
        try:
            dispatch_alert(
                session,
                severity=verdict.severity,
                title=verdict.title,
                message=verdict.message,
                fingerprint=verdict.fingerprint,
                poster=poster,
                details=verdict.details,
            )
            fired += 1
        except Exception:  # noqa: BLE001 — defensive
            logger.exception("DR alert dispatch for %s failed", rule.__name__)
    if fired:
        logger.info("dispatched %d DR alert(s) this tick", fired)
