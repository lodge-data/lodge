"""Safety net: ask a worker to drain persisted access governance work."""

from __future__ import annotations

from sqlmodel import Session


def run_scheduled_access_governance(_session: Session) -> None:
    """Dispatch the maintenance actor; let broker errors fail this scheduled attempt."""
    from backend.workers.access_governance import drain_access_governance

    drain_access_governance.send()


__all__ = ["run_scheduled_access_governance"]
