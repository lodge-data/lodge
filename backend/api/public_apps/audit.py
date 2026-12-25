"""Audit evidence of public-app links that were refused, and counts of served ones.

A refused link on the manifest route (the entry point a visitor or a guesser
reaches first) is written to the audit log with the token's namespace prefix,
the reason and the address, as embed redemptions are. The audit log is one hash
chain for the whole deployment, so this process writes at most
``REFUSAL_AUDITS_PER_MINUTE`` such rows a minute; past that, refusals are only
counted. Served manifests and bundles are counted, never written as rows: a
consumer app's every visit would otherwise become an audit write.
"""

from __future__ import annotations

import threading
import time

from fastapi import Request
from prometheus_client import Counter

from backend.api.deps import get_session
from backend.core.ops.audit_log import record_event
from backend.modules.public_apps import audit_prefix

REFUSAL_AUDITS_PER_MINUTE = 60

PUBLIC_APP_RESPONSES = Counter(
    "lodge_public_app_served_total",
    "Public-app manifest and bundle responses, by route and outcome.",
    labelnames=("route", "outcome"),
)
#: End-user tokens on sign-in publications: ``verified``, ``refused`` or ``missing``.
PUBLIC_APP_END_USER_TOKENS = Counter(
    "lodge_public_app_end_user_tokens_total",
    "End-user tokens presented to signed-in public apps, by outcome.",
    labelnames=("outcome",),
)


class _RefusalAuditBudget:
    """At most ``limit`` refusal audit rows per minute from this process."""

    def __init__(self, limit: int) -> None:
        self._limit = limit
        self._window = 0
        self._count = 0
        self._lock = threading.Lock()

    def admit(self) -> bool:
        with self._lock:
            window = int(time.monotonic() // 60)
            if window != self._window:
                self._window, self._count = window, 0
            self._count += 1
            return self._count <= self._limit


_budget = _RefusalAuditBudget(REFUSAL_AUDITS_PER_MINUTE)


def record_refused_link(token: str, reason: str, request: Request) -> None:
    """Audit one refused link, unless this process is over its audit rate."""

    PUBLIC_APP_RESPONSES.labels("manifest", "refused").inc()
    if not _budget.admit():
        return
    with get_session() as session:
        record_event(
            session=session,
            event_type="public_app.link_refused",
            outcome="failure",
            target_type="public_app_publication",
            ip_address=request.client.host if request.client else None,
            user_agent=request.headers.get("user-agent"),
            details={"token_prefix": audit_prefix(token), "reason": reason[:64]},
        )
        session.commit()


__all__ = [
    "PUBLIC_APP_END_USER_TOKENS",
    "PUBLIC_APP_RESPONSES",
    "REFUSAL_AUDITS_PER_MINUTE",
    "record_refused_link",
]
