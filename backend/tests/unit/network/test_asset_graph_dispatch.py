"""Tests for the sensor-to-asset runtime dispatcher."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.modules.asset_graph import (
    SensorDispatchRequest,
    SensorDispatchResult,
    asset,
    dispatch_sensor_triggered_assets,
    sensor,
)
from backend.tests.unit.network.asset_graph_dispatch_test_helpers import clear_registries, emit

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_registries():
    clear_registries()
    yield
    clear_registries()


class TestEmptyState:
    def test_empty_event_window_returns_no_op(self, db_session: Session) -> None:
        result = dispatch_sensor_triggered_assets(db_session)
        assert isinstance(result, SensorDispatchResult)
        assert result.events_scanned == 0
        assert result.distinct_verbs == 0
        assert result.triggered_keys == ()
        assert result.run is None

    def test_events_but_no_sensors_no_op(self, db_session: Session) -> None:
        emit(db_session, verb="asset.tag.added")
        result = dispatch_sensor_triggered_assets(db_session)
        assert result.distinct_verbs == 1
        assert result.triggered_keys == ()
        assert result.run is None

    def test_sensor_without_registered_asset_drops(
        self,
        db_session: Session,
    ) -> None:
        """Forward-compat: a sensor declares a target before its
        @asset module has been imported. The dispatcher logs +
        drops; next tick after the asset registers picks it up."""

        @sensor(
            name="orphan",
            triggers=["asset.tag.added"],
            targets=["future.asset"],
        )
        def _h():  # pragma: no cover - registry-only
            return None

        emit(db_session, verb="asset.tag.added")
        result = dispatch_sensor_triggered_assets(db_session)
        assert result.triggered_keys == ("future.asset",)
        assert result.unregistered_dropped == ("future.asset",)
        assert result.run is None


class TestDispatch:
    def test_due_retry_does_not_starve_new_sensor_events(self, db_session: Session) -> None:
        """A bounded retry drain must not prevent the same tick from scanning events."""
        retry_calls: list[str] = []
        sensor_calls: list[str] = []

        @asset(key="retry.asset")
        def _retry(*, context):
            retry_calls.append("retry")
            return "retried"

        @asset(key="new.asset")
        def _new(*, context):
            sensor_calls.append("sensor")
            return "new"

        @sensor(
            name="on-new-event",
            triggers=["asset.new"],
            targets=["new.asset"],
        )
        def _h():  # pragma: no cover
            return None

        now = datetime.now(timezone.utc)
        db_session.add(
            AssetGraphExecution(
                asset_key="retry.asset",
                dedupe_key=f"retry-{uuid.uuid4()}",
                source="test",
                next_attempt_at=now - timedelta(seconds=1),
            )
        )
        db_session.commit()
        emit(db_session, verb="asset.new", emitted_at=now)

        result = dispatch_sensor_triggered_assets(db_session, now=now)

        assert result.events_scanned == 1
        assert result.run is not None
        assert result.run.succeeded == 2
        assert retry_calls == ["retry"]
        assert sensor_calls == ["sensor"]

    def test_sensor_triggers_asset_compute(self, db_session: Session) -> None:
        """Happy path: an event matching a sensor's verb pattern
        runs the target asset's compute function."""
        ran = []

        @asset(key="probe.asset")
        def _compute(*, context):
            ran.append(("probe", context.now))
            return "ok"

        @sensor(
            name="on-tag",
            triggers=["asset.tag.added"],
            targets=["probe.asset"],
        )
        def _h():  # pragma: no cover
            return None

        emit(db_session, verb="asset.tag.added")
        result = dispatch_sensor_triggered_assets(db_session)
        assert result.run is not None
        assert result.run.succeeded == 1
        assert result.run.failed == 0
        assert len(ran) == 1
        assert ran[0][0] == "probe"
        execution = db_session.exec(
            select(AssetGraphExecution).where(col(AssetGraphExecution.asset_key) == "probe.asset")
        ).one()
        assert execution.status == AssetGraphExecutionStatus.SUCCEEDED
        assert execution.source == "sensor"

    def test_sensor_dispatch_preserves_request_metadata(self, db_session: Session) -> None:
        """Sensor-supplied trigger metadata reaches the target compute."""
        seen_metadata: list[dict[str, object]] = []

        @asset(key="metadata.target")
        def _compute(*, context):
            seen_metadata.append(dict(context.metadata))
            return "ok"

        @sensor(
            name="metadata-on-trigger",
            triggers=["asset.tag.added"],
            targets=["metadata.target"],
        )
        def _h():
            return SensorDispatchRequest(
                asset_key="metadata.target",
                metadata={"projection_trigger_kind": "event"},
            )

        emit(db_session, verb="asset.tag.added")
        result = dispatch_sensor_triggered_assets(db_session)

        assert result.run is not None
        assert result.run.succeeded == 1
        execution = db_session.exec(
            select(AssetGraphExecution).where(
                col(AssetGraphExecution.asset_key) == "metadata.target"
            )
        ).one()
        assert seen_metadata == [
            {"projection_trigger_kind": "event", "asset_graph_execution_id": str(execution.id)}
        ]

    def test_dispatch_walks_upstream_in_topological_order(self, db_session: Session) -> None:
        """Sensor fires the downstream; the runtime walks every
        registered upstream first so deps land before the
        downstream reads them. Pin the order with a recorder."""
        order = []

        @asset(key="upstream.a")
        def _a(*, context):
            order.append("a")
            return "a"

        @asset(key="downstream.b", deps=["upstream.a"])
        def _b(*, context):
            order.append("b")
            assert "upstream.a" in context.upstream
            return "b"

        @sensor(
            name="on-trigger",
            triggers=["asset.tag.added"],
            targets=["downstream.b", "upstream.a"],
        )
        def _h():  # pragma: no cover
            return None

        emit(db_session, verb="asset.tag.added")
        result = dispatch_sensor_triggered_assets(db_session)
        assert result.run is not None
        assert result.run.succeeded == 2
        assert order == ["a", "b"]

    def test_sensor_targets_only_downstream_runtime_walks_upstreams(
        self, db_session: Session
    ) -> None:
        """Critical regression: a sensor that targets ONLY the
        downstream (the natural way to write one - 'fire the leaf,
        the runtime walks up') must produce a plan that includes
        every transitive upstream. Without this, the downstream's
        compute runs with an empty upstream dict, silently producing
        wrong output."""
        order = []

        @asset(key="upstream.a")
        def _a(*, context):
            order.append("a")
            return "a"

        @asset(key="middle.b", deps=["upstream.a"])
        def _b(*, context):
            order.append("b")
            assert context.upstream["upstream.a"] == "a"
            return "b"

        @asset(key="downstream.c", deps=["middle.b"])
        def _c(*, context):
            order.append("c")
            assert context.upstream["middle.b"] == "b"
            return "c"

        @sensor(
            name="downstream-only",
            triggers=["asset.tag.added"],
            # Sensor only targets the leaf - the runtime is responsible
            # for walking up to upstream.a + middle.b before invoking
            # downstream.c's compute.
            targets=["downstream.c"],
        )
        def _h():  # pragma: no cover
            return None

        emit(db_session, verb="asset.tag.added")
        result = dispatch_sensor_triggered_assets(db_session)
        assert result.run is not None
        assert result.run.succeeded == 3
        assert result.run.failed == 0
        # All three computes ran in topological order so each
        # downstream had its upstream's actual return value.
        assert order == ["a", "b", "c"]

    def test_outside_lookback_window_ignored(self, db_session: Session) -> None:
        """Events older than the lookback don't fire sensors -
        bounds the per-tick scan."""

        @asset(key="probe.asset")
        def _compute(*, context):
            return "ok"

        @sensor(
            name="on-tag",
            triggers=["asset.tag.added"],
            targets=["probe.asset"],
        )
        def _h():  # pragma: no cover
            return None

        old = datetime.now(timezone.utc) - timedelta(hours=2)
        emit(db_session, verb="asset.tag.added", emitted_at=old)
        result = dispatch_sensor_triggered_assets(db_session, lookback=timedelta(hours=1))
        # Lookback is 1h, event is 2h old -> out of window.
        assert result.distinct_verbs == 0
        assert result.run is None
