"""Project-branch and source write-back tasks kept out of the central scheduler registry."""

from __future__ import annotations

from backend.core.ops.scheduled_tasks.base import PeriodicTask


def branch_tasks() -> list[PeriodicTask]:
    from backend.core.ops.tasks.ontology.source_writeback_queue import (
        run_scheduled_source_writeback_queue,
    )
    from backend.core.ops.tasks.system.main_compaction import run_scheduled_main_compaction
    from backend.core.ops.tasks.system.project_branch_release import (
        run_scheduled_project_branch_release,
    )

    return [
        PeriodicTask(
            name="project_branch_release_1m",
            description=(
                "Return a branch to active once the merge or delete run holding "
                "it has ended. The run dispatch sweep terminalizes the run; it knows "
                "nothing about the branch, and a branch left in 'merging' has no "
                "route out: no merge, no switch, no cancel"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_project_branch_release,
        ),
        PeriodicTask(
            name="main_compaction_1m",
            description=(
                "Queue the next Main compaction slice when none is live: fold the "
                "oldest merged member's rows into base, throttled to a share of the "
                "database's IOPS, then purge its branch history and mark it compacted"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_main_compaction,
        ),
        PeriodicTask(
            name="source_writeback_queue_1m",
            description=(
                "Write queued source edits once Lodge may edit their source: an edit "
                "kept in Lodge while a login lacked edit permission or needed "
                "reconnecting reaches its source through the normal conflict check"
            ),
            cron="*/1 * * * *",
            handler=run_scheduled_source_writeback_queue,
        ),
    ]
