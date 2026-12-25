"""Tests for the auto-materialization policy evaluator."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Optional

import pytest

from backend.modules.asset_graph import (
    StaleReason,
    _clear_registry,
    asset,
    build_graph,
    evaluate_policies,
)
from backend.modules.asset_graph.core.types import AssetKey

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset():
    _clear_registry()
    yield
    _clear_registry()


def _noop():
    return None


def _ts(now: datetime, *, minutes: int = 0, hours: int = 0, days: int = 0) -> datetime:
    return now - timedelta(minutes=minutes, hours=hours, days=days)


class TestFreshnessSla:
    def test_never_materialized_with_sla_is_due(self) -> None:
        @asset(key="daily", freshness_sla=timedelta(hours=24))
        def _a():
            return _noop()

        graph = build_graph()
        now = datetime.now(timezone.utc)
        plan = evaluate_policies(graph, now=now, last_materialized={"daily": None})
        assert plan.to_materialize == frozenset({"daily"})
        assert plan.decisions[0].reasons == frozenset({StaleReason.NEVER_MATERIALIZED})

    def test_never_materialized_without_sla_is_dormant(self) -> None:
        # On-demand assets don't wake up just because nobody asked
        # — no SLA, no schedule.
        @asset(key="on_demand")
        def _a():
            return _noop()

        graph = build_graph()
        now = datetime.now(timezone.utc)
        plan = evaluate_policies(graph, now=now, last_materialized={"on_demand": None})
        assert plan.to_materialize == frozenset()

    def test_sla_exceeded_triggers(self) -> None:
        @asset(key="hourly", freshness_sla=timedelta(hours=1))
        def _a():
            return _noop()

        graph = build_graph()
        now = datetime.now(timezone.utc)
        plan = evaluate_policies(
            graph,
            now=now,
            last_materialized={"hourly": _ts(now, hours=2)},
        )
        assert plan.to_materialize == frozenset({"hourly"})
        assert StaleReason.FRESHNESS_EXPIRED in plan.decisions[0].reasons

    def test_sla_not_yet_exceeded_stays_fresh(self) -> None:
        @asset(key="hourly", freshness_sla=timedelta(hours=1))
        def _a():
            return _noop()

        graph = build_graph()
        now = datetime.now(timezone.utc)
        plan = evaluate_policies(
            graph,
            now=now,
            last_materialized={"hourly": _ts(now, minutes=30)},
        )
        assert plan.to_materialize == frozenset()


class TestUpstreamFresher:
    def _seed(self):
        @asset(key="raw")
        def _raw():
            return _noop()

        @asset(key="cleaned", deps=["raw"])
        def _cleaned():
            return _noop()

        @asset(key="report", deps=["cleaned"])
        def _report():
            return _noop()

        return build_graph()

    def test_downstream_stale_when_upstream_fresher(self) -> None:
        graph = self._seed()
        now = datetime.now(timezone.utc)
        # raw just materialized; cleaned/report are older.
        plan = evaluate_policies(
            graph,
            now=now,
            last_materialized={
                "raw": _ts(now, minutes=5),
                "cleaned": _ts(now, hours=1),
                "report": _ts(now, hours=2),
            },
        )
        # Both cleaned and report are downstream of raw, and both
        # are older than raw. Both re-run.
        assert plan.to_materialize == frozenset({"cleaned", "report"})
        for d in plan.decisions:
            assert StaleReason.UPSTREAM_FRESHER in d.reasons

    def test_order_preserves_topology(self) -> None:
        graph = self._seed()
        now = datetime.now(timezone.utc)
        plan = evaluate_policies(
            graph,
            now=now,
            last_materialized={
                "raw": _ts(now, minutes=5),
                "cleaned": _ts(now, hours=1),
                "report": _ts(now, hours=2),
            },
        )
        # cleaned must be materialized before report so the
        # scheduler-driven re-run reads fresh cleaned output.
        assert plan.order == ("cleaned", "report")

    def test_transitive_upstream_triggers(self) -> None:
        graph = self._seed()
        now = datetime.now(timezone.utc)
        # raw is fresher than cleaned; report (grandchild) is even
        # older. report triggers via transitive upstream even
        # though its direct parent (cleaned) wasn't re-materialized
        # this tick (the scheduler will do that, ordered by topo).
        plan = evaluate_policies(
            graph,
            now=now,
            last_materialized={
                "raw": _ts(now, minutes=5),
                "cleaned": _ts(now, hours=1),
                "report": _ts(now, hours=2),
            },
        )
        assert "report" in plan.to_materialize

    def test_recursive_dependency_chain_orders_every_stale_descendant(self) -> None:
        """A fresher root recursively stales every downstream
        descendant and keeps execution order topological."""

        @asset(key="raw")
        def _raw():
            return _noop()

        @asset(key="cleaned", deps=["raw"])
        def _cleaned():
            return _noop()

        @asset(key="features", deps=["cleaned"])
        def _features():
            return _noop()

        @asset(key="model", deps=["features"])
        def _model():
            return _noop()

        @asset(key="dashboard", deps=["model"])
        def _dashboard():
            return _noop()

        graph = build_graph()
        now = datetime.now(timezone.utc)
        plan = evaluate_policies(
            graph,
            now=now,
            last_materialized={
                "raw": _ts(now, minutes=1),
                "cleaned": _ts(now, hours=1),
                "features": _ts(now, hours=2),
                "model": _ts(now, hours=3),
                "dashboard": _ts(now, hours=4),
            },
        )

        assert plan.to_materialize == frozenset({"cleaned", "features", "model", "dashboard"})
        assert plan.order == ("cleaned", "features", "model", "dashboard")
        assert [d.key for d in plan.decisions] == [
            "cleaned",
            "features",
            "model",
            "dashboard",
        ]
        assert all(StaleReason.UPSTREAM_FRESHER in d.reasons for d in plan.decisions)


class TestCombinedReasons:
    def test_both_reasons_reported(self) -> None:
        # An asset that has both an expired SLA AND a fresher
        # upstream should report both reasons so admin tooling can
        # show the full picture.
        @asset(key="raw")
        def _raw():
            return _noop()

        @asset(key="joined", deps=["raw"], freshness_sla=timedelta(hours=1))
        def _joined():
            return _noop()

        graph = build_graph()
        now = datetime.now(timezone.utc)
        plan = evaluate_policies(
            graph,
            now=now,
            last_materialized={
                "raw": _ts(now, minutes=5),  # fresher than joined
                "joined": _ts(now, hours=3),  # SLA was 1h, age 3h
            },
        )
        decision = next(d for d in plan.decisions if d.key == "joined")
        assert StaleReason.FRESHNESS_EXPIRED in decision.reasons
        assert StaleReason.UPSTREAM_FRESHER in decision.reasons


class TestMissingTimestamps:
    def test_missing_entry_treated_as_never_materialized(self) -> None:
        # If last_materialized omits a key entirely, treat as None
        # (never materialized). Prevents KeyError if the caller
        # forgets to include every key.
        @asset(key="orphan", freshness_sla=timedelta(hours=1))
        def _orphan():
            return _noop()

        graph = build_graph()
        now = datetime.now(timezone.utc)
        # Intentionally pass an empty dict.
        ts_map: dict[AssetKey, Optional[datetime]] = {}
        plan = evaluate_policies(graph, now=now, last_materialized=ts_map)
        assert plan.to_materialize == frozenset({"orphan"})


class TestTimezoneTolerance:
    def test_naive_db_timestamps_normalized_to_utc(self) -> None:
        # Some DB driver paths return naive datetimes even when the
        # column is DateTime(timezone=True). Evaluator must not
        # TypeError on mixed naive/aware — regression guard for
        # the runtime crash path the 10.4 task would have hit.
        @asset(key="hourly", freshness_sla=timedelta(hours=1))
        def _a():
            return _noop()

        graph = build_graph()
        now = datetime.now(timezone.utc)
        naive_ts = (now - timedelta(hours=2)).replace(tzinfo=None)
        plan = evaluate_policies(graph, now=now, last_materialized={"hourly": naive_ts})
        # 2h ago vs 1h SLA → should fire FRESHNESS_EXPIRED without
        # raising TypeError.
        assert StaleReason.FRESHNESS_EXPIRED in plan.decisions[0].reasons


class TestUpstreamNeverMaterialized:
    def test_missing_upstream_does_not_flag_downstream(self) -> None:
        # Downstream is materialized; upstream never was (absent
        # from the map). Intent: an upstream with no data cannot
        # be "fresher than" the downstream — the downstream is
        # NOT flagged upstream-fresher. (The upstream, if it has
        # an SLA, fires NEVER_MATERIALIZED on its own row.)
        @asset(key="raw")
        def _raw():
            return _noop()

        @asset(key="derived", deps=["raw"])
        def _d():
            return _noop()

        graph = build_graph()
        now = datetime.now(timezone.utc)
        plan = evaluate_policies(
            graph,
            now=now,
            last_materialized={
                "raw": None,
                "derived": _ts(now, minutes=30),
            },
        )
        # derived has no SLA; raw has no SLA. Neither fires.
        assert plan.to_materialize == frozenset()


class TestDeterministicOrder:
    def test_order_stable_when_multiple_stale(self) -> None:
        # Two independent stale roots both become due. Order must
        # come from the graph's topological (lex-tied) sort so
        # repeated runs don't churn.
        @asset(key="zeta", freshness_sla=timedelta(hours=1))
        def _z():
            return _noop()

        @asset(key="alpha", freshness_sla=timedelta(hours=1))
        def _a():
            return _noop()

        @asset(key="mu", freshness_sla=timedelta(hours=1))
        def _m():
            return _noop()

        graph = build_graph()
        now = datetime.now(timezone.utc)
        plan = evaluate_policies(
            graph,
            now=now,
            last_materialized={
                "zeta": _ts(now, hours=2),
                "alpha": _ts(now, hours=2),
                "mu": _ts(now, hours=2),
            },
        )
        assert plan.order == ("alpha", "mu", "zeta")
