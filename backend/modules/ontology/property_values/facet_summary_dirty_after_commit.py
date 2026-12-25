"""Schedule property-facet-summary dirty-marking for after a writer's own transaction commits.

``sync_entity_property_values`` / ``sync_relationship_property_values`` (and
the set-based batch resync paths) run inside the calling writer's own
transaction -- extraction per entity, registry entity/relationship
creation, the ``property_writeback`` pipeline node, entity edits, and
similar hot paths. Marking the shared per-(project, property) summary rows
dirty INSIDE that transaction would hold their row locks until the writer
commits: concurrent extraction/edit transactions on one project would
serialize on those rows, and two writers touching overlapping property sets
in different orders could deadlock.

Scheduled here instead: the write path stashes the affected (project,
properties) -- or ``None`` for "mark the whole project" (a batch resync that
does not cheaply know which property names it touched) -- in
``session.info``, and a global ``after_commit`` listener performs the
actual UPDATE in its OWN short transaction, on a fresh session/connection,
once the writer's data is durably committed. The row locks this mark takes
are then held only as long as that one statement, never for the length of
the writer's transaction.

Correctness:

* A refresh that publishes between the writer's commit and this mark fires
  anyway right after -- it just re-marks a row the refresh already
  (correctly) left fresh. A no-op cost, not a bug.
* If the process dies between the writer's commit and this mark (killed,
  OOM, crash before the ``after_commit`` callback runs), the mark is lost.
  The sweep's 24h staleness backstop
  (``facet_summary.mark_stale_rows_dirty``) bounds that row's worst-case
  staleness the same as any other write this module does not cover.
"""

from __future__ import annotations

import logging
import uuid

from sqlalchemy import event
from sqlalchemy.orm import Session as OrmSession
from sqlmodel import Session

logger = logging.getLogger(__name__)

_KEY = "facet_summary_dirty_marks"


def schedule_facet_summary_dirty_mark(
    session: Session, project_id: uuid.UUID, property_names: set[str] | None
) -> None:
    """Record ``project_id`` (scoped to ``property_names``, or the whole
    project when ``None``) to mark dirty once this session's current
    transaction commits. Calls within the same transaction merge: a
    whole-project mark always wins over a narrower one scheduled either
    before or after it.
    """

    pending: dict[uuid.UUID, set[str] | None] = session.info.setdefault(_KEY, {})
    if project_id in pending and pending[project_id] is None:
        return  # already whole-project; nothing narrower changes that
    if property_names is None:
        pending[project_id] = None
        return
    merged = set(pending.get(project_id) or ())
    merged.update(property_names)
    pending[project_id] = merged


@event.listens_for(OrmSession, "after_commit")
def _dispatch_scheduled_facet_summary_dirty_marks(session: OrmSession) -> None:
    pending: dict[uuid.UUID, set[str] | None] = session.info.pop(_KEY, None)  # type: ignore[assignment]
    if not pending:
        return
    try:
        from backend.modules.ontology.property_values.facet_summary import (
            mark_project_facet_summary_dirty,
            mark_project_properties_facet_summary_dirty,
        )

        # A fresh Session, not the one this event fired on: SQLAlchemy
        # refuses further SQL on a session mid-``after_commit`` ("session is
        # in 'committed' state"). Bound to the SAME connection the writer's
        # session used (``get_bind()``), not a disconnected one from a
        # global factory: in production that connection is idle and about
        # to be released back to the pool, so a new session on it is a
        # genuinely independent, short transaction; in tests, where a
        # savepoint-isolated fixture holds one outer transaction on one
        # connection for the whole test, this is also the only way the
        # mark ends up visible to (and rolled back with) that same test.
        fresh_session = Session(
            bind=session.get_bind(), join_transaction_mode="create_savepoint"
        )
        try:
            for project_id, property_names in pending.items():
                if property_names is None:
                    mark_project_facet_summary_dirty(fresh_session, project_id)
                else:
                    # Sorted: a deterministic lock order across writers that
                    # mark overlapping property sets in different orders.
                    mark_project_properties_facet_summary_dirty(
                        fresh_session, project_id, sorted(property_names)
                    )
            fresh_session.commit()
        finally:
            fresh_session.close()
    except Exception:
        logger.exception("Failed to mark committed property-facet-summary rows dirty")


@event.listens_for(OrmSession, "after_rollback")
def _discard_rolled_back_facet_summary_dirty_marks(session: OrmSession) -> None:
    session.info.pop(_KEY, None)


__all__ = ["schedule_facet_summary_dirty_mark"]
