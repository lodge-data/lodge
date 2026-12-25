"""Partitioned dispatch tests for sensor-triggered asset execution."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.modules.asset_graph import (
    SensorDispatchRequest,
    asset,
    dispatch_sensor_triggered_assets,
    sensor,
)
from backend.modules.asset_graph.core.dynamic_partitions import (
    DynamicPartitionsSpec,
    add_partition_key,
)
from backend.modules.asset_graph.dispatch.status import upsert_execution_status
from backend.tests.unit.network.asset_graph_dispatch_test_helpers import clear_registries, emit

pytestmark = pytest.mark.unit


@pytest.fixture(autouse=True)
def _reset_registries():
    clear_registries()
    yield
    clear_registries()


class TestPartitionedDispatch:
    def test_partitioned_target_uses_event_asset_id_as_partition_key(
        self, db_session: Session
    ) -> None:
        """Critical regression: when a sensor fires a partitioned
        @asset, the dispatcher must extract the partition_key from
        each event's ``asset_id`` and run the materialization once
        per (target, partition_key) pair.

        Before this fix the dispatcher built a single plan with no
        partition_keys map and called run_plan once. The partitioned
        compute then raised at the boundary
        (``entities requires a partition_key``), every
        ``document.ingested`` event in the window was silently
        dropped, and zero entities were ever extracted from a
        connector-driven ingest.
        """
        spec = DynamicPartitionsSpec(name="docs-test")
        seen_keys: list[str | None] = []

        @asset(key="part.target", partitions=spec)
        def _compute(*, context):
            seen_keys.append(context.partition_key)
            return f"ran:{context.partition_key}"

        @sensor(
            name="on-doc-ingested",
            triggers=["document.ingested"],
            targets=["part.target"],
        )
        def _h():  # pragma: no cover
            return None

        # Two events for two distinct partition keys + a duplicate
        # of the first -> dispatcher must dedupe.
        doc_a = uuid.uuid4()
        doc_b = uuid.uuid4()
        for k in (doc_a, doc_b, doc_a):
            add_partition_key(db_session, spec, str(k))
        emit(db_session, verb="document.ingested", asset_id=doc_a)
        emit(db_session, verb="document.ingested", asset_id=doc_b)
        emit(db_session, verb="document.ingested", asset_id=doc_a)

        result = dispatch_sensor_triggered_assets(db_session)
        assert result.run is not None
        # Two distinct partition keys ran -> two successes; the
        # duplicate event for doc_a did not double-fire.
        assert result.run.succeeded == 2
        assert result.run.failed == 0
        assert sorted(seen_keys) == sorted([str(doc_a), str(doc_b)])

    def test_succeeded_sensor_execution_is_not_replayed_for_same_event(
        self, db_session: Session
    ) -> None:
        spec = DynamicPartitionsSpec(name="docs-replay-test")
        seen_keys: list[str | None] = []

        @asset(key="part.replay.target", partitions=spec)
        def _compute(*, context):
            seen_keys.append(context.partition_key)
            return "ok"

        @sensor(
            name="replay-on-doc-ingested",
            triggers=["document.ingested"],
            targets=["part.replay.target"],
        )
        def _h():  # pragma: no cover
            return None

        doc_id = uuid.uuid4()
        add_partition_key(db_session, spec, str(doc_id))
        event_at = datetime.now(timezone.utc) - timedelta(minutes=1)
        emit(
            db_session,
            verb="document.ingested",
            asset_id=doc_id,
            emitted_at=event_at,
        )

        first = dispatch_sensor_triggered_assets(db_session)
        second = dispatch_sensor_triggered_assets(db_session)

        assert first.run is not None
        assert first.run.succeeded == 1
        assert second.run is None or second.run.succeeded == 0
        assert seen_keys == [str(doc_id)]
        execution = db_session.exec(
            select(AssetGraphExecution).where(
                col(AssetGraphExecution.asset_key) == "part.replay.target"
            )
        ).one()
        assert execution.status == AssetGraphExecutionStatus.SUCCEEDED

    def test_newer_event_replays_after_previous_success(self, db_session: Session) -> None:
        spec = DynamicPartitionsSpec(name="docs-newer-replay-test")
        seen_keys: list[str | None] = []

        @asset(key="part.newer.target", partitions=spec)
        def _compute(*, context):
            seen_keys.append(context.partition_key)
            return "ok"

        @sensor(
            name="newer-on-doc-ingested",
            triggers=["document.ingested"],
            targets=["part.newer.target"],
        )
        def _h():  # pragma: no cover
            return None

        doc_id = uuid.uuid4()
        add_partition_key(db_session, spec, str(doc_id))
        base = datetime.now(timezone.utc) - timedelta(minutes=2)
        emit(db_session, verb="document.ingested", asset_id=doc_id, emitted_at=base)
        first = dispatch_sensor_triggered_assets(db_session, now=base + timedelta(seconds=10))
        assert first.run is not None
        assert first.run.succeeded == 1

        emit(
            db_session,
            verb="document.ingested",
            asset_id=doc_id,
            emitted_at=base + timedelta(minutes=1),
        )
        second = dispatch_sensor_triggered_assets(db_session, now=base + timedelta(minutes=2))

        assert second.run is not None
        assert second.run.succeeded == 1
        assert seen_keys == [str(doc_id), str(doc_id)]

    def test_partitioned_dispatch_caps_pairs_per_tick(self, db_session: Session) -> None:
        """A backlog must not all run synchronously in one tick -
        each partitioned compute is LLM-backed and can take minutes.
        Without a cap, 100 backlog events = 100 sequential calls,
        wedging the scheduler past its running_timeout. The cap
        drains oldest-first across ticks instead."""
        spec = DynamicPartitionsSpec(name="docs-cap-test")
        ran: list[str] = []

        @asset(key="part.cap.target", partitions=spec)
        def _compute(*, context):
            ran.append(context.partition_key)
            return None

        @sensor(
            name="cap-on-doc-ingested",
            triggers=["document.ingested"],
            targets=["part.cap.target"],
        )
        def _h():  # pragma: no cover
            return None

        # 8 distinct partition keys; cap=3 -> only 3 run this tick.
        keys = [uuid.uuid4() for _ in range(8)]
        for k in keys:
            add_partition_key(db_session, spec, str(k))
        # Emit oldest-first so the FIFO cap selects the first 3.
        base = datetime.now(timezone.utc) - timedelta(minutes=10)
        for i, k in enumerate(keys):
            emit(
                db_session,
                verb="document.ingested",
                asset_id=k,
                emitted_at=base + timedelta(seconds=i),
            )
        result = dispatch_sensor_triggered_assets(db_session, partition_cap=3)
        assert result.run is not None
        assert result.run.succeeded == 3
        assert ran == [str(k) for k in keys[:3]]

        # The processed events stay in the lookback but no longer take a slot,
        # so each later tick reaches the next three.
        dispatch_sensor_triggered_assets(db_session, partition_cap=3)
        assert ran == [str(k) for k in keys[:6]]
        dispatch_sensor_triggered_assets(db_session, partition_cap=3)
        assert ran == [str(k) for k in keys]

    def test_processed_ontology_events_leave_the_cap_to_new_uploads(
        self, db_session: Session
    ) -> None:
        """A project with more mapped tables than the cap: the hour-old
        events its mappings already processed must not crowd out the
        table that was just replaced."""
        spec = DynamicPartitionsSpec(name="docs-ontology-cap-test")

        @asset(key="entities", partitions=spec)
        def _compute(*, context):
            raise AssertionError("entities extraction must not run in the sensor tick")

        @sensor(
            name="ontology-cap-chunks-to-entities",
            triggers=["document.chunks.materialized"],
            targets=["entities"],
        )
        def _h():  # pragma: no cover
            return None

        base = datetime.now(timezone.utc) - timedelta(minutes=30)
        processed = [uuid.uuid4() for _ in range(3)]
        for offset, key in enumerate(processed):
            add_partition_key(db_session, spec, str(key))
            emitted_at = base + timedelta(seconds=offset)
            emit(
                db_session, verb="document.chunks.materialized", asset_id=key, emitted_at=emitted_at
            )
            upsert_execution_status(
                db_session,
                asset_key="entities",
                partition_key=str(key),
                source="sensor_ontology_border",
                status=AssetGraphExecutionStatus.SUCCEEDED,
                now=emitted_at + timedelta(minutes=1),
                tenant_id=None,
                trigger_event_at=emitted_at,
            )
        replaced = uuid.uuid4()
        add_partition_key(db_session, spec, str(replaced))
        emit(db_session, verb="document.chunks.materialized", asset_id=replaced)
        db_session.commit()

        dispatch_sensor_triggered_assets(db_session, partition_cap=2)

        queued = db_session.exec(
            select(AssetGraphExecution.partition_key)
            .where(col(AssetGraphExecution.asset_key) == "entities")
            .where(
                col(AssetGraphExecution.partition_key).in_([str(k) for k in [*processed, replaced]])
            )
            .where(col(AssetGraphExecution.status) == AssetGraphExecutionStatus.QUEUED)
        ).all()
        assert queued == [str(replaced)]

    def test_sensor_queues_ontology_leaf_instead_of_running_inline(
        self,
        db_session: Session,
    ) -> None:
        spec = DynamicPartitionsSpec(name="docs-ontology-sensor-test")

        @asset(key="entities", partitions=spec)
        def _compute(*, context):
            raise AssertionError("entities extraction must not run in the sensor tick")

        @sensor(
            name="document-chunks-to-entities",
            triggers=["document.chunks.materialized"],
            targets=["entities"],
        )
        def _h():  # pragma: no cover
            return SensorDispatchRequest(asset_key="entities")

        document_id = uuid.uuid4()
        add_partition_key(db_session, spec, str(document_id))
        emit(db_session, verb="document.chunks.materialized", asset_id=document_id)

        result = dispatch_sensor_triggered_assets(db_session)

        assert result.run is None
        execution = db_session.exec(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.asset_key) == "entities")
            .where(col(AssetGraphExecution.partition_key) == str(document_id))
        ).one()
        assert execution.status == AssetGraphExecutionStatus.QUEUED
        assert execution.source == "sensor_ontology_border"

    def test_partitioned_target_skips_events_without_asset_id(self, db_session: Session) -> None:
        """A verb match without an ``asset_id`` (e.g. a system-wide
        event) cannot become a partition key. Dispatcher skips
        rather than passing None and crashing the compute."""
        spec = DynamicPartitionsSpec(name="docs-test-2")
        ran = []

        @asset(key="part.target.2", partitions=spec)
        def _compute(*, context):
            ran.append(context.partition_key)
            return None

        @sensor(
            name="on-broadcast",
            triggers=["broadcast.test"],
            targets=["part.target.2"],
        )
        def _h():  # pragma: no cover
            return None

        # Event with no asset_id at all.
        emit(db_session, verb="broadcast.test", asset_id=None)

        result = dispatch_sensor_triggered_assets(db_session)
        # No (target, partition_key) pair to run -> no compute fired.
        assert result.run is None or result.run.succeeded == 0
        assert ran == []
