"""Write queued source edits once Lodge may edit their source.

An edit to a field whose source is set up but not yet open to Lodge (no
edit permission, a login to reconnect, a column to pick) is kept and queued in the
write-back ledger. Each tick writes the queued edits whose source now takes
them, through the same conflict check as any edit, a bounded slice at a
time so one slow provider cannot hold the scheduler.
"""

from __future__ import annotations

import logging

from sqlmodel import Session

from backend.modules.ontology.source_writeback.merge_writeback import write_back_waiting_edits

logger = logging.getLogger(__name__)

#: Edits written per tick; the rest wait for the next minute.
EDITS_PER_TICK = 50


def run_scheduled_source_writeback_queue(session: Session) -> dict[str, int]:
    counts = write_back_waiting_edits(session, limit=EDITS_PER_TICK)
    if any(key != "waiting" for key in counts):
        logger.info("source write-back queue: %s", counts)
    return counts
