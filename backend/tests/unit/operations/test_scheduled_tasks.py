"""Unit tests for the scheduled task registry and its helpers.

Covers the pure helpers (cron parsing, is_due logic, registry build) and
the run_task orchestration against an in-memory test double session.
Full scheduler-loop integration is tested via the scheduler's own
smoke test (which runs against a real postgres testcontainer).
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import MagicMock

import pytest

import backend.core.ops.scheduled_tasks as task_ops
from backend.core.ops.scheduled_tasks import (
    PeriodicTask,
    compute_next_run,
    is_due,
    resolve_cron,
    run_task,
)
from backend.core.ops.scheduled_tasks.cancellation import ScheduledTaskCancelled
from backend.models.operations.scheduled_task_states import ScheduledTaskState

pytestmark = pytest.mark.unit


class TestResolveCron:
    def test_returns_default_when_no_override(self):
        assert resolve_cron("0 3 * * *", None) == "0 3 * * *"
        assert resolve_cron("0 3 * * *", "") == "0 3 * * *"

    def test_returns_override_when_valid(self):
        assert resolve_cron("0 3 * * *", "*/5 * * * *") == "*/5 * * * *"

    def test_falls_back_to_default_on_invalid(self):
        # A garbage cron expression should not crash; fall back.
        result = resolve_cron("0 3 * * *", "not a cron")
        assert result == "0 3 * * *"


class TestComputeNextRun:
    def test_daily_at_03_00(self):
        now = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)
        nxt = compute_next_run("0 3 * * *", now)
        assert nxt == datetime(2026, 4, 9, 3, 0, 0, tzinfo=timezone.utc)

    def test_hourly(self):
        now = datetime(2026, 4, 8, 12, 30, 0, tzinfo=timezone.utc)
        nxt = compute_next_run("0 * * * *", now)
        assert nxt == datetime(2026, 4, 8, 13, 0, 0, tzinfo=timezone.utc)

    def test_preserves_utc_tzinfo(self):
        now = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)
        assert compute_next_run("0 3 * * *", now).tzinfo == timezone.utc

    def test_handles_naive_input(self):
        """A naive datetime should be treated as UTC rather than crashing."""
        now = datetime(2026, 4, 8, 12, 0, 0)  # naive
        nxt = compute_next_run("0 3 * * *", now)
        assert nxt.tzinfo == timezone.utc


class TestIsDue:
    def test_no_state_is_due(self):
        now = datetime(2026, 4, 8, tzinfo=timezone.utc)
        assert is_due(None, now) is True

    def test_null_next_run_at_is_due(self):
        state = ScheduledTaskState(task_name="x", next_run_at=None)
        now = datetime(2026, 4, 8, tzinfo=timezone.utc)
        assert is_due(state, now) is True

    def test_future_next_run_at_is_not_due(self):
        future = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)
        state = ScheduledTaskState(task_name="x", next_run_at=future)
        now = datetime(2026, 4, 8, 11, 0, 0, tzinfo=timezone.utc)
        assert is_due(state, now) is False

    def test_past_next_run_at_is_due(self):
        past = datetime(2026, 4, 8, 11, 0, 0, tzinfo=timezone.utc)
        state = ScheduledTaskState(task_name="x", next_run_at=past)
        now = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)
        assert is_due(state, now) is True

    def test_exact_boundary_is_due(self):
        now = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)
        state = ScheduledTaskState(task_name="x", next_run_at=now)
        assert is_due(state, now) is True


class TestRegistry:
    def _setup_defaults(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(task_ops.settings, "scheduled_backup_enabled", True)
        monkeypatch.setattr(task_ops.settings, "scheduled_retention_enabled", True)
        monkeypatch.setattr(task_ops.settings, "scheduled_llm_refresh_enabled", True)
        monkeypatch.setattr(task_ops.settings, "scheduled_backup_cron", "")
        monkeypatch.setattr(task_ops.settings, "scheduled_retention_cron", "")
        monkeypatch.setattr(task_ops.settings, "scheduled_llm_refresh_cron", "")

    def test_registry_has_all_three_tasks(self, monkeypatch: pytest.MonkeyPatch):
        self._setup_defaults(monkeypatch)

        registry = task_ops.get_registry()
        names = [t.name for t in registry]
        assert "backup_daily" in names
        assert "retention_purge_daily" in names
        assert "llm_models_sync_daily" in names

    def test_scratch_reclamation_runs_before_long_serial_maintenance(self):
        registry = task_ops.get_registry()

        assert registry[0].name == "materialization_scratch_reclamation_1m"
        assert next(i for i, task in enumerate(registry) if task.name == "health_compute_6h") > 0

    def test_registry_includes_database_metering(self, monkeypatch: pytest.MonkeyPatch):
        self._setup_defaults(monkeypatch)

        task = next(
            item for item in task_ops.get_registry() if item.name == "database_metering_30m"
        )
        assert task.cron == "15,45 * * * *"
        assert task.enabled is True

    def test_building_the_registry_registers_every_adopted_run_kind(self):
        """The dispatch loop sweeps the registry, so an unimported kind is unswept.

        Adopting the shared lifecycle means deleting your own recovery sweep,
        so the scheduler must name every adopter in its explicit tuple.

        Run in a subprocess on purpose. In-process this asserts nothing: any
        earlier test that touched the purge or branch modules would have
        registered their kinds already, and the assertion would pass on a
        scheduler process that never imports them.
        """

        import json
        import os
        import subprocess
        import sys

        probe = (
            "from backend.core.ops.scheduled_tasks.registry import get_registry;"
            "get_registry();"
            "from backend.core.ops.tasks.system.run_recovery import ADOPTED_RUN_KINDS;"
            "import json,sys;"
            "sys.stdout.write(json.dumps(sorted(k.name for k in ADOPTED_RUN_KINDS)))"
        )
        completed = subprocess.run(
            [sys.executable, "-c", probe],
            capture_output=True,
            text=True,
            env=os.environ.copy(),
            timeout=180,
        )
        assert completed.returncode == 0, completed.stderr
        registered = set(json.loads(completed.stdout))
        assert {
            "tabular_materialization",
            "tabular_mapping_purge",
            "project_branch_run",
        } <= registered

    def test_env_override_applies(self, monkeypatch: pytest.MonkeyPatch):
        self._setup_defaults(monkeypatch)
        monkeypatch.setattr(task_ops.settings, "scheduled_backup_cron", "*/10 * * * *")

        registry = task_ops.get_registry()
        backup = next(t for t in registry if t.name == "backup_daily")
        assert backup.cron == "*/10 * * * *"

    def test_backup_runs_on_a_worker_not_in_the_tick(self, monkeypatch: pytest.MonkeyPatch):
        # Inline, the dump holds the scheduler tick for as long as it runs.
        self._setup_defaults(monkeypatch)
        monkeypatch.setattr(task_ops.settings, "backup_timeout_seconds", 10_800)

        backup = next(t for t in task_ops.get_registry() if t.name == "backup_daily")
        assert backup.runs_on_worker is True
        assert backup.running_window() == timedelta(hours=3, minutes=15)

    def test_storage_metering_runs_on_a_worker_not_in_the_tick(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Inline, the long object listing starves run recovery.
        self._setup_defaults(monkeypatch)

        metering = next(t for t in task_ops.get_registry() if t.name == "storage_metering_30m")
        assert metering.runs_on_worker is True

    def test_asset_graph_sensors_run_on_a_worker_not_in_the_tick(
        self, monkeypatch: pytest.MonkeyPatch
    ):
        # Inline, a triggered projection rebuild holds the tick for as long as it runs.
        self._setup_defaults(monkeypatch)
        monkeypatch.setattr(task_ops.settings, "scheduled_asset_graph_sensors_enabled", True)

        sensors = next(t for t in task_ops.get_registry() if t.name == "asset_graph_sensors_2m")
        assert sensors.runs_on_worker is True
        assert sensors.running_window() == timedelta(hours=1)

    def test_run_recovery_is_not_a_tick_task(self, monkeypatch: pytest.MonkeyPatch):
        # The dispatch loop runs it on its own thread; a tick copy would sweep
        # twice and stall with the tick again.
        self._setup_defaults(monkeypatch)

        assert "run_recovery_1m" not in {t.name for t in task_ops.get_registry()}

    def test_invalid_env_override_falls_back(self, monkeypatch: pytest.MonkeyPatch):
        self._setup_defaults(monkeypatch)
        monkeypatch.setattr(task_ops.settings, "scheduled_backup_cron", "bogus")

        registry = task_ops.get_registry()
        backup = next(t for t in registry if t.name == "backup_daily")
        # Default from the registry
        assert backup.cron == "0 3 * * 0"

    def test_model_catalog_sync_runs_daily_on_a_worker(self, monkeypatch: pytest.MonkeyPatch):
        self._setup_defaults(monkeypatch)

        registry = task_ops.get_registry()
        llm_task = next(t for t in registry if t.name == "llm_models_sync_daily")
        assert llm_task.cron == "0 */6 * * *"
        assert llm_task.enabled is True
        assert llm_task.runs_on_worker is True

    def test_llm_refresh_can_be_disabled(self, monkeypatch: pytest.MonkeyPatch):
        self._setup_defaults(monkeypatch)
        monkeypatch.setattr(task_ops.settings, "scheduled_llm_refresh_enabled", False)

        registry = task_ops.get_registry()
        llm_task = next(t for t in registry if t.name == "llm_models_sync_daily")
        assert llm_task.enabled is False

    def test_registry_has_ontology_history_purge(self, monkeypatch: pytest.MonkeyPatch):
        self._setup_defaults(monkeypatch)
        monkeypatch.setattr(task_ops.settings, "scheduled_ontology_history_purge_enabled", True)
        monkeypatch.setattr(task_ops.settings, "scheduled_ontology_history_purge_cron", "")

        registry = task_ops.get_registry()
        task = next(t for t in registry if t.name == "ontology_history_purge_daily")
        assert task.cron == "45 4 * * *"
        assert task.enabled is True

    def test_registry_refreshes_registered_ontology_summary_projections(self):
        registry = task_ops.get_registry()
        task = next(
            item for item in registry if item.name == "ontology_summary_projection_refresh_1m"
        )
        assert task.cron == "*/1 * * * *"
        assert task.enabled is True

    def test_ontology_history_purge_can_be_disabled(self, monkeypatch: pytest.MonkeyPatch):
        self._setup_defaults(monkeypatch)
        monkeypatch.setattr(task_ops.settings, "scheduled_ontology_history_purge_enabled", False)

        registry = task_ops.get_registry()
        task = next(t for t in registry if t.name == "ontology_history_purge_daily")
        assert task.enabled is False


class TestRunTask:
    # These tests drive ``run_task`` with a MagicMock session, which has no
    # SQLAlchemy event dispatch, so each task opts out of the statement bound.
    # The bound itself is covered on real Postgres in
    # tests/integration/test_scheduled_task_statement_bound.py.
    def _fake_session_with_state(self, existing: ScheduledTaskState | None = None) -> Any:
        """Build a MagicMock session that returns existing on execute().scalars().first()."""
        session = MagicMock()
        scalars = MagicMock()
        scalars.first.return_value = existing
        result = MagicMock()
        result.scalars.return_value = scalars
        session.execute.return_value = result
        session.add = MagicMock()
        session.commit = MagicMock()
        session.refresh = MagicMock()
        return session

    def test_success_records_state(self):
        session = self._fake_session_with_state(None)
        called = {"n": 0}

        def handler(_s):
            called["n"] += 1

        task = PeriodicTask(
            name="t1", description="", cron="0 3 * * *", handler=handler, statement_timeout_ms=None
        )
        now = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)

        result = run_task(session, task, now=now)

        assert called["n"] == 1
        assert result.last_status == "success"
        assert result.last_error is None
        assert result.last_run_at == now
        assert result.last_duration_ms is not None
        assert result.next_run_at is not None
        assert result.next_run_at > now

    def test_failure_records_error(self):
        session = self._fake_session_with_state(None)

        def handler(_s):
            raise RuntimeError("pg_dump failed")

        task = PeriodicTask(
            name="t2", description="", cron="0 3 * * *", handler=handler, statement_timeout_ms=None
        )
        now = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)

        result = run_task(session, task, now=now)

        assert result.last_status == "failure"
        assert result.last_error is not None
        assert "pg_dump failed" in result.last_error
        assert result.next_run_at is not None

    def test_queued_cancel_skips_handler(self):
        existing = ScheduledTaskState(
            task_name="t_cancel",
            last_status="queued",
            cancel_requested_at=datetime(2026, 4, 8, 11, 0, 0, tzinfo=timezone.utc),
        )
        session = self._fake_session_with_state(existing)
        called = {"n": 0}

        def handler(_s):
            called["n"] += 1

        task = PeriodicTask(
            name="t_cancel",
            description="",
            cron="0 3 * * *",
            handler=handler,
            statement_timeout_ms=None,
        )
        now = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)

        result = run_task(session, task, now=now)

        assert called["n"] == 0
        assert result.last_status == "cancelled"
        assert result.last_error is None
        assert result.last_duration_ms == 0
        assert result.next_run_at is not None

    def test_handler_cancellation_records_cancelled(self):
        session = self._fake_session_with_state(None)

        def handler(_s):
            raise ScheduledTaskCancelled("operator cancelled")

        task = PeriodicTask(
            name="t_cancel_running",
            description="",
            cron="0 3 * * *",
            handler=handler,
            statement_timeout_ms=None,
        )
        now = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)

        result = run_task(session, task, now=now)

        assert result.last_status == "cancelled"
        assert result.last_error is None
        assert result.progress_phase == "cancelled"
        assert result.progress_message == "operator cancelled"

    def test_long_error_is_truncated(self):
        session = self._fake_session_with_state(None)

        def handler(_s):
            raise RuntimeError("x" * 5000)

        task = PeriodicTask(
            name="t3", description="", cron="0 3 * * *", handler=handler, statement_timeout_ms=None
        )
        now = datetime(2026, 4, 8, tzinfo=timezone.utc)

        result = run_task(session, task, now=now)
        assert result.last_error is not None
        assert len(result.last_error) <= 2000

    def test_existing_state_reused(self):
        existing = ScheduledTaskState(
            task_name="t4",
            last_run_at=datetime(2026, 4, 7, tzinfo=timezone.utc),
            last_status="success",
        )
        session = self._fake_session_with_state(existing)

        def handler(_s):
            pass

        task = PeriodicTask(
            name="t4", description="", cron="0 3 * * *", handler=handler, statement_timeout_ms=None
        )
        now = datetime(2026, 4, 8, 12, 0, 0, tzinfo=timezone.utc)

        result = run_task(session, task, now=now)
        assert result.task_name == "t4"
        assert result.last_run_at == now
        # Previous run time was overwritten
        assert result.last_run_at != datetime(2026, 4, 7, tzinfo=timezone.utc)


class TestSlotIsClaimedOnStart:
    """A task killed mid-run must not re-fire the moment a worker returns.

    The FOR UPDATE lock on the state row lasts only until the next commit,
    and a long handler is expected to commit mid-run. ``next_run_at`` is
    therefore the only thing preventing a duplicate, so it has to move to the
    next slot when the task starts rather than when it finishes. Otherwise a
    container converge during the nightly backup starts a second full
    pg_dump.
    """

    def _session(self, existing: ScheduledTaskState | None = None) -> Any:
        session = MagicMock()
        scalars = MagicMock()
        scalars.first.return_value = existing
        result = MagicMock()
        result.scalars.return_value = scalars
        session.execute.return_value = result
        return session

    def test_next_run_at_advances_before_the_handler_runs(self):
        session = self._session(None)
        seen: dict[str, Any] = {}

        def handler(_s):
            # Whatever the handler does, and however it is interrupted, the
            # slot it is serving is already spoken for.
            seen["next_run_at"] = state_holder["state"].next_run_at

        task = PeriodicTask(
            name="claim",
            description="",
            cron="0 3 * * *",
            handler=handler,
            statement_timeout_ms=None,
        )
        now = datetime(2026, 4, 8, 3, 0, 0, tzinfo=timezone.utc)

        state_holder: dict[str, Any] = {}
        original_add = session.add

        def capture_add(obj):
            state_holder["state"] = obj
            return original_add(obj)

        session.add = capture_add

        result = run_task(session, task, now=now)

        assert seen["next_run_at"] == datetime(2026, 4, 9, 3, 0, 0, tzinfo=timezone.utc)
        assert result.next_run_at == datetime(2026, 4, 9, 3, 0, 0, tzinfo=timezone.utc)

    def test_a_handler_that_dies_leaves_the_slot_claimed(self):
        """The crash path is the one that mattered: state must still advance."""
        session = self._session(None)
        state_holder: dict[str, Any] = {}
        original_add = session.add

        def capture_add(obj):
            state_holder.setdefault("state", obj)
            return original_add(obj)

        session.add = capture_add

        def handler(_s):
            raise RuntimeError("worker converged mid-dump")

        task = PeriodicTask(
            name="crash",
            description="",
            cron="0 3 * * *",
            handler=handler,
            statement_timeout_ms=None,
        )
        now = datetime(2026, 4, 8, 3, 0, 0, tzinfo=timezone.utc)

        result = run_task(session, task, now=now)

        assert result.last_status == "failure"
        assert result.next_run_at == datetime(2026, 4, 9, 3, 0, 0, tzinfo=timezone.utc)
        # And a scheduler tick a minute later must not consider it due again.
        assert not is_due(result, datetime(2026, 4, 8, 3, 1, 0, tzinfo=timezone.utc))
