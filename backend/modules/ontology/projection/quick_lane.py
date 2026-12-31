"""Which materializations an always-on worker runs, instead of the batch Job.

The batch Job scales to zero, so a delivery that finds no execution running
waits for a container to start: tens of seconds, for a load that usually takes
one or two. Loads expected to be short go to ``quick_materialization``, which
a standing worker serves. A small table is not proof of a short load (its
records may touch a large graph), so the mapping's last completed run decides
too: a mapping that ran long goes back to the Job and cannot hold up the
people waiting on this queue.
"""

from __future__ import annotations

from datetime import timedelta

from sqlmodel import Session, col, select

from backend.core.runtime.fair_turns import utc
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.project_slots import is_small_run

#: The longest a mapping's last run may have taken for the next to be quick.
QUICK_RUN_LIMIT = timedelta(seconds=30)


def is_quick_run(session: Session, run: TabularOntologyMaterializationRun) -> bool:
    """Whether ``run`` is small and its mapping's last completed run was short."""

    if not is_small_run(int(run.rows_total or 0)):
        return False
    last = session.exec(
        select(
            TabularOntologyMaterializationRun.first_claimed_at,
            TabularOntologyMaterializationRun.completed_at,
        )
        .where(
            TabularOntologyMaterializationRun.mapping_id == run.mapping_id,
            TabularOntologyMaterializationRun.status == "completed",
            col(TabularOntologyMaterializationRun.first_claimed_at).is_not(None),
            col(TabularOntologyMaterializationRun.completed_at).is_not(None),
        )
        .order_by(col(TabularOntologyMaterializationRun.started_at).desc())
        .limit(1)
        .execution_options(include_all_project_branches=True)
    ).one_or_none()
    if last is None:
        return True
    claimed_at, completed_at = last
    return utc(completed_at) - utc(claimed_at) <= QUICK_RUN_LIMIT


__all__ = ["QUICK_RUN_LIMIT", "is_quick_run"]
