"""A scheduled health run must yield the scheduler's tick.

A count cap is not a time cap, and on this deployment the difference was an
outage. The scheduler runs every periodic task AND connector dispatch inside
one tick on one session, so a health task that takes eleven minutes is eleven
minutes in which no connector is dispatched and no feed updates. A
5000-asset batch reached that easily.

Yielding is safe because the task takes assets missing a lineage_status metric
first, so a run that stops early just leaves a shorter backlog for the next.
"""

import time

from backend.core.ops.tasks.system import health


class _Descriptor:
    def __init__(self, index: int):
        self.index = index
        self.tenant_id = None


def _assets(count: int):
    return [(_Descriptor(i), None) for i in range(count)]


def test_a_run_without_a_budget_processes_everything(monkeypatch):
    monkeypatch.setattr(health, "compute_asset_health", lambda *a, **k: 1)
    metrics, failed, processed = health._compute_batch(None, _assets(25))
    assert (metrics, failed, processed) == (25, 0, 25)


def test_a_run_stops_once_the_budget_is_spent(monkeypatch):
    def slow(*_args, **_kwargs):
        time.sleep(0.01)
        return 1

    monkeypatch.setattr(health, "compute_asset_health", slow)
    metrics, failed, processed = health._compute_batch(
        None, _assets(500), budget_seconds=0.05
    )
    assert processed < 500, "the budget did not stop the run"
    assert processed > 0, "the budget stopped the run before any work"
    assert metrics == processed and failed == 0


def test_the_budget_is_checked_between_assets_never_inside_one(monkeypatch):
    # A run must leave whole assets committed rather than one half measured,
    # so a started asset always finishes.
    seen = []

    def record(*_args, **_kwargs):
        seen.append(1)
        time.sleep(0.02)
        return 2

    monkeypatch.setattr(health, "compute_asset_health", record)
    metrics, _failed, processed = health._compute_batch(
        None, _assets(10), budget_seconds=0.03
    )
    assert processed == len(seen)
    assert metrics == 2 * processed


def test_the_scheduled_budget_is_short_enough_to_protect_the_tick():
    # Connector dispatch shares the tick, and the fastest feeds run every 15
    # minutes, so a health run must be a small fraction of that.
    assert 0 < health._SCHEDULED_RUN_BUDGET_SECONDS <= 120
