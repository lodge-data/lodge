"""Remove Library trash that has stayed past its 30-day window."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone

from sqlmodel import Session

from backend.modules.library.items import TRASH_RETENTION
from backend.modules.library.operations import purge_expired

SWEEP_BATCH = 200


@dataclass(frozen=True)
class LibraryTrashSweepResult:
    items_purged: int


def run_scheduled_library_trash_purge(session: Session) -> LibraryTrashSweepResult:
    """Purge each expired trash batch for good, a bounded number per run."""
    purged = purge_expired(session, datetime.now(timezone.utc) - TRASH_RETENTION, SWEEP_BATCH)
    session.commit()
    return LibraryTrashSweepResult(items_purged=purged)
