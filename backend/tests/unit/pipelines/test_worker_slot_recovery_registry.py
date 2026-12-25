"""A full worker queue must not prevent recovery of its capacity."""

from backend.core.ops.scheduled_tasks.registry_metering import metering_tasks


def test_worker_slot_recovery_runs_in_the_scheduler_without_a_worker_slot():
    tasks = {task.name: task for task in metering_tasks()}
    for name in ("azure_worker_slot_recovery_1m", "vm_worker_slot_recovery_1m"):
        assert tasks[name].enabled
        assert tasks[name].cron == "*/1 * * * *"
        assert not tasks[name].runs_on_worker
