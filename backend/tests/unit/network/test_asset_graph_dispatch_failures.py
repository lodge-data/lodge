"""Failure and retry tests for sensor-triggered asset execution."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

import pytest
from sqlmodel import Session, col, select

import backend.core.ops.drain_lease as drain_lease
from backend.core.middleware.tenant_context import get_tenant_id
from backend.core.ops.drain_lease import JOB_ACTIVE_PREFIX
from backend.models.assets.graph_executions import AssetGraphExecution, AssetGraphExecutionStatus
from backend.models.events.domain_events import DomainEvent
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
from backend.modules.asset_graph.dispatch.retry import drain_retry_queue
from backend.modules.asset_graph.dispatch.status import next_retry_rows
from backend.modules.asset_graph.runtime.runner import (
    AssetRunResult,
    MaterializationRunResult,
    RunStatus,
)
from backend.modules.ontology.projection.async_runs import (
    POST_COMMIT_MATERIALIZATION_DISPATCHES,
)
from backend.tests.unit.network.asset_graph_dispatch_test_helpers import clear_registries, emit

pytestmark = pytest.mark.unit


class _FakeLeaseRedis:
    def __init__(self) -> None:
        self.keys: dict[str, str] = {}

    def set(self, key: str, value: str, ex: int | None = None) -> None:
        self.keys[key] = value

    def expire(self, key: str, ttl: int) -> None:
        pass

    def delete(self, key: str) -> None:
        self.keys.pop(key, None)


@pytest.fixture(autouse=True)
def _reset_registries():
    clear_registries()
    yield
    clear_registries()


class TestDispatchFailures:
    def test_retry_dispatches_child_only_after_asset_success_commit(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        observed: list[AssetGraphExecutionStatus] = []

        @asset(key="tabular_ontology")
        def _queue_child(*, context):
            context.session.info.setdefault(POST_COMMIT_MATERIALIZATION_DISPATCHES, set()).add(
                (uuid.uuid4(), None)
            )
            return {"status": "queued"}

        now = datetime.now(timezone.utc)
        db_session.add(
            AssetGraphExecution(
                asset_key="tabular_ontology",
                partition_key=str(uuid.uuid4()),
                dedupe_key=f"auto-child-{uuid.uuid4()}",
                source="sensor_ontology_border",
                next_attempt_at=now - timedelta(seconds=1),
            )
        )
        db_session.commit()

        def observe_dispatch(**_kwargs) -> None:
            row = db_session.exec(
                select(AssetGraphExecution).where(
                    col(AssetGraphExecution.asset_key) == "tabular_ontology"
                )
            ).one()
            observed.append(row.status)

        monkeypatch.setattr(
            "backend.modules.ontology.projection.materialization_run_kind."
            "dispatch_materialization_run",
            observe_dispatch,
        )

        drain_retry_queue(db_session, now=now, limit=1)

        assert observed == [AssetGraphExecutionStatus.SUCCEEDED]

    def test_retry_broker_failure_keeps_committed_asset_success(
        self,
        db_session: Session,
        caplog: pytest.LogCaptureFixture,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        @asset(key="tabular_ontology")
        def _queue_child(*, context):
            context.session.info.setdefault(POST_COMMIT_MATERIALIZATION_DISPATCHES, set()).add(
                (uuid.uuid4(), None)
            )

        now = datetime.now(timezone.utc)
        db_session.add(
            AssetGraphExecution(
                asset_key="tabular_ontology",
                partition_key=str(uuid.uuid4()),
                dedupe_key=f"auto-child-failure-{uuid.uuid4()}",
                source="sensor_ontology_border",
                next_attempt_at=now - timedelta(seconds=1),
            )
        )
        db_session.commit()
        monkeypatch.setattr(
            "backend.modules.ontology.projection.materialization_run_kind."
            "dispatch_materialization_run",
            lambda **_kwargs: (_ for _ in ()).throw(RuntimeError("broker unavailable")),
        )

        drain_retry_queue(db_session, now=now, limit=1)

        row = db_session.exec(
            select(AssetGraphExecution).where(
                col(AssetGraphExecution.asset_key) == "tabular_ontology"
            )
        ).one()
        assert row.status == AssetGraphExecutionStatus.SUCCEEDED
        assert "broker offer failed" in caplog.text

    def test_failed_compute_propagates_to_run_result(self, db_session: Session) -> None:
        """A compute that raises lands as FAILED in the run summary;
        the dispatcher still commits + returns cleanly so the
        scheduler's next tick isn't poisoned by aborted-tx state."""

        @asset(key="bad.asset")
        def _broken(*, context):
            raise RuntimeError("explode")

        @sensor(
            name="on-tag",
            triggers=["asset.tag.added"],
            targets=["bad.asset"],
        )
        def _h():  # pragma: no cover
            return None

        emit(db_session, verb="asset.tag.added")
        result = dispatch_sensor_triggered_assets(db_session)
        assert result.run is not None
        assert result.run.failed == 1
        assert result.run.succeeded == 0

    def test_failed_compute_is_persisted_and_dead_lettered_after_retries(
        self,
        db_session: Session,
    ) -> None:
        @asset(key="dead.asset")
        def _broken(*, context):
            raise RuntimeError("still broken")

        @sensor(
            name="on-dead",
            triggers=["asset.dead"],
            targets=["dead.asset"],
        )
        def _h():  # pragma: no cover
            return None

        emit(db_session, verb="asset.dead")

        result = dispatch_sensor_triggered_assets(db_session)
        assert result.run is not None
        assert result.run.failed == 1

        row = db_session.exec(
            select(AssetGraphExecution).where(col(AssetGraphExecution.asset_key) == "dead.asset")
        ).one()
        assert row.status == AssetGraphExecutionStatus.QUEUED
        assert row.attempts == 0

        for expected_attempts in (1, 2, 3):
            row.next_attempt_at = datetime.now(timezone.utc) - timedelta(seconds=1)
            db_session.add(row)
            db_session.commit()
            result = dispatch_sensor_triggered_assets(db_session)
            assert result.run is not None
            row = db_session.get(AssetGraphExecution, row.id)
            assert row is not None
            assert row.attempts == expected_attempts

        assert row.status == AssetGraphExecutionStatus.DEAD_LETTER
        assert row.dead_lettered_at is not None

    def test_partition_aware_ontology_sensor_queues_then_skips_upstream_on_retry(
        self, db_session: Session
    ) -> None:
        spec = DynamicPartitionsSpec(name="docs-sensor")
        calls: list[tuple[str, str | None]] = []

        @asset(key="document.chunks", partitions=spec)
        def _chunks(*, context):
            calls.append(("chunks", context.partition_key))
            return {"chunks": 1}

        @asset(key="entities", deps={"document.chunks"}, partitions=spec)
        def _entities(*, context):
            calls.append(("entities", context.partition_key))
            return {"entities": 1}

        @sensor(
            name="entities-on-chunks-materialized",
            triggers=["document.chunks.materialized"],
            targets=["entities"],
        )
        def _handler(*, event: DomainEvent):
            return (
                SensorDispatchRequest(
                    asset_key="entities",
                    partition_key=str(event.asset_id),
                    include_upstream=False,
                ),
            )

        doc_id = uuid.uuid4()
        add_partition_key(db_session, spec, str(doc_id))
        emit(db_session, verb="document.chunks.materialized", asset_id=doc_id)

        queued = dispatch_sensor_triggered_assets(db_session)

        assert queued.run is None
        execution = db_session.exec(
            select(AssetGraphExecution)
            .where(col(AssetGraphExecution.asset_key) == "entities")
            .where(col(AssetGraphExecution.partition_key) == str(doc_id))
        ).one()
        assert execution.status == AssetGraphExecutionStatus.QUEUED
        assert execution.source == "sensor_ontology_border"
        assert calls == []

        drained = dispatch_sensor_triggered_assets(db_session)

        assert drained.run is not None
        assert drained.run.succeeded == 1
        assert calls == [("entities", str(doc_id))]

    def test_retry_queue_passes_execution_metadata_to_asset(self, db_session: Session) -> None:
        spec = DynamicPartitionsSpec(name="docs-retry-metadata")
        seen_metadata: list[dict] = []
        seen_tenants: list[uuid.UUID | None] = []

        @asset(key="entities", partitions=spec)
        def _entities(*, context):
            seen_metadata.append(dict(context.metadata))
            seen_tenants.append(get_tenant_id())
            return {"entities": 1}

        doc_id = uuid.uuid4()
        add_partition_key(db_session, spec, str(doc_id))
        tenant_id = uuid.uuid4()
        row = AssetGraphExecution(
            asset_key="entities",
            partition_key=str(doc_id),
            dedupe_key=f"legacy\x1fentities\x1f{doc_id}",
            source="sensor_ontology_border",
            tenant_id=tenant_id,
            next_attempt_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        db_session.add(row)
        db_session.commit()

        runs = drain_retry_queue(db_session, now=datetime.now(timezone.utc))

        assert len(runs) == 1
        assert seen_metadata == [
            {
                "asset_graph_execution_id": str(row.id),
                "asset_graph_execution_source": "sensor_ontology_border",
            }
        ]
        assert seen_tenants == [tenant_id]

    def test_retry_run_holds_a_drain_lease_for_deploys(
        self, db_session: Session, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        """A deploy rolls the worker under a run that holds no lease; a
        projection rebuild was restarted on every merge until it dead-lettered."""
        fake = _FakeLeaseRedis()
        monkeypatch.setattr(drain_lease, "_redis_client", lambda: fake)
        spec = DynamicPartitionsSpec(name="docs-retry-lease")
        held_during_run: list[dict[str, str]] = []

        @asset(key="entities", partitions=spec)
        def _entities(*, context):
            held_during_run.append(dict(fake.keys))
            return {"entities": 1}

        doc_id = uuid.uuid4()
        add_partition_key(db_session, spec, str(doc_id))
        row = AssetGraphExecution(
            asset_key="entities",
            partition_key=str(doc_id),
            dedupe_key=f"legacy\x1fentities\x1f{doc_id}",
            source="manual_network_workspace",
            next_attempt_at=datetime.now(timezone.utc) - timedelta(seconds=1),
        )
        db_session.add(row)
        db_session.commit()

        runs = drain_retry_queue(db_session, now=datetime.now(timezone.utc))

        assert len(runs) == 1
        [(key, label)] = held_during_run[0].items()
        assert key.startswith(f"{JOB_ACTIVE_PREFIX}asset-graph:")
        assert label == (
            f"asset=entities execution={row.id} partition={doc_id} {drain_lease.holder_tag()}"
        )
        # Released once the run is over, so the next deploy is not delayed.
        assert fake.keys == {}

        # A per-document ontology leaf run is seconds long and arrives with
        # every upload; it must not keep the deploy gate busy.
        leaf_doc = uuid.uuid4()
        add_partition_key(db_session, spec, str(leaf_doc))
        db_session.add(
            AssetGraphExecution(
                asset_key="entities",
                partition_key=str(leaf_doc),
                dedupe_key=f"legacy\x1fentities\x1f{leaf_doc}",
                source="sensor_ontology_border",
                next_attempt_at=datetime.now(timezone.utc) - timedelta(seconds=1),
            )
        )
        db_session.commit()
        held_during_run.clear()
        assert len(drain_retry_queue(db_session, now=datetime.now(timezone.utc))) == 1
        assert held_during_run == [{}]

    def test_failed_partition_queue_is_tenant_scoped(self, db_session: Session) -> None:
        spec = DynamicPartitionsSpec(name="docs-tenant-retry")
        seen_tenants: list[uuid.UUID | None] = []

        @asset(key="tenant.dead.asset", partitions=spec)
        def _broken(*, context):
            seen_tenants.append(get_tenant_id())
            raise RuntimeError("tenant scoped failure")

        @sensor(
            name="on-tenant-dead",
            triggers=["asset.tenant.dead"],
            targets=["tenant.dead.asset"],
        )
        def _h():  # pragma: no cover
            return None

        partition = uuid.uuid4()
        tenant_a = uuid.uuid4()
        tenant_b = uuid.uuid4()
        add_partition_key(db_session, spec, str(partition))
        emit(db_session, verb="asset.tenant.dead", asset_id=partition, tenant_id=tenant_a)
        emit(db_session, verb="asset.tenant.dead", asset_id=partition, tenant_id=tenant_b)

        result = dispatch_sensor_triggered_assets(db_session, partition_cap=10)

        assert result.run is not None
        assert result.run.failed == 2
        rows = list(
            db_session.exec(
                select(AssetGraphExecution).where(
                    col(AssetGraphExecution.asset_key) == "tenant.dead.asset"
                )
            ).all()
        )
        assert {row.tenant_id for row in rows} == {tenant_a, tenant_b}
        assert set(seen_tenants) == {tenant_a, tenant_b}

    def test_retry_selection_does_not_starve_document_entities(
        self,
        db_session: Session,
    ) -> None:
        now = datetime.now(timezone.utc)
        for index in range(8):
            db_session.add(
                AssetGraphExecution(
                    asset_key="tabular_ontology",
                    partition_key=f"mapping-{index}",
                    dedupe_key=f"priority-{index}",
                    source="pipeline_border",
                    next_attempt_at=now - timedelta(minutes=10, seconds=index),
                )
            )
        db_session.add(
            AssetGraphExecution(
                asset_key="entities",
                partition_key="document-1",
                dedupe_key="document-1",
                source="sensor_ontology_border",
                next_attempt_at=now - timedelta(minutes=1),
            )
        )
        db_session.commit()

        rows = next_retry_rows(db_session, now=now, limit=4)

        assert len(rows) == 4
        assert [row.asset_key for row in rows[:2]] == ["tabular_ontology", "tabular_ontology"]
        assert any(row.asset_key == "entities" for row in rows)

    def test_retry_selection_fills_priority_capacity_when_no_entities_are_due(
        self,
        db_session: Session,
    ) -> None:
        now = datetime.now(timezone.utc)
        for index in range(5):
            db_session.add(
                AssetGraphExecution(
                    asset_key="tabular_agent_entities",
                    partition_key=f"mapping-{index}",
                    dedupe_key=f"priority-only-{index}",
                    source="pipeline_border",
                    next_attempt_at=now - timedelta(minutes=5, seconds=index),
                )
            )
        db_session.commit()

        rows = next_retry_rows(db_session, now=now, limit=4)

        assert len(rows) == 4
        assert {row.asset_key for row in rows} == {"tabular_agent_entities"}

    def test_retry_drain_survives_aborted_transaction_from_captured_failure(
        self,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        """A compute failure captured in per_asset (not raised) can leave the
        shared session in an aborted transaction (e.g. UndefinedTable). The
        drain must roll that back before writing queue state — previously the
        status write itself raised InFailedSqlTransaction, killing the drain
        pass and stranding the row so every later drain died on it."""
        from sqlalchemy import text

        now = datetime.now(timezone.utc)
        row = AssetGraphExecution(
            asset_key="entities",
            partition_key="document-9",
            dedupe_key="legacy\x1fentities\x1fdocument-9",
            source="sensor_ontology_border",
            status=AssetGraphExecutionStatus.QUEUED,
            next_attempt_at=now - timedelta(seconds=1),
        )
        db_session.add(row)
        db_session.commit()
        db_session.refresh(row)

        def _fake_dispatch(
            session,
            asset_key,
            *,
            partition_key=None,
            now=None,
            include_upstream=True,
            metadata=None,
        ):
            try:
                session.exec(text('SELECT * FROM "no_such_table_dispatch_retry"'))
            except Exception:
                # The runner captures compute failures into per_asset the
                # same way, leaving the session transaction aborted.
                pass
            return MaterializationRunResult(
                per_asset=(
                    AssetRunResult(
                        key=asset_key,
                        status=RunStatus.FAILED,
                        duration_ms=1,
                        error="relation does not exist",
                    ),
                ),
            )

        monkeypatch.setattr(
            "backend.modules.asset_graph.dispatch.retry.dispatch_single_asset",
            _fake_dispatch,
        )

        runs = drain_retry_queue(db_session, now=now, limit=1)

        assert len(runs) == 1
        db_session.refresh(row)
        assert row.status == AssetGraphExecutionStatus.QUEUED
        assert row.attempts == 1
        assert row.last_error == "relation does not exist"
        assert row.next_attempt_at is not None

    def test_retry_drain_preserves_running_cancellation(
        self,
        db_session: Session,
        monkeypatch: pytest.MonkeyPatch,
    ) -> None:
        now = datetime.now(timezone.utc)
        row = AssetGraphExecution(
            asset_key="entities",
            partition_key="document-1",
            dedupe_key="legacy\x1fentities\x1fdocument-1",
            source="sensor_ontology_border",
            status=AssetGraphExecutionStatus.QUEUED,
            next_attempt_at=now - timedelta(seconds=1),
        )
        db_session.add(row)
        db_session.commit()
        db_session.refresh(row)

        def _fake_dispatch(
            session,
            asset_key,
            *,
            partition_key=None,
            now=None,
            include_upstream=True,
            metadata=None,
        ):
            running = session.get(AssetGraphExecution, row.id)
            assert running is not None
            assert running.status == AssetGraphExecutionStatus.RUNNING
            running.status = AssetGraphExecutionStatus.CANCELLED
            running.last_error = "cancelled by admin"
            session.add(running)
            session.commit()
            return MaterializationRunResult(
                per_asset=(
                    AssetRunResult(
                        key=asset_key,
                        status=RunStatus.SUCCESS,
                        duration_ms=1,
                    ),
                ),
            )

        monkeypatch.setattr(
            "backend.modules.asset_graph.dispatch.retry.dispatch_single_asset",
            _fake_dispatch,
        )

        runs = drain_retry_queue(db_session, now=now, limit=1)

        assert len(runs) == 1
        db_session.refresh(row)
        assert row.status == AssetGraphExecutionStatus.CANCELLED
        assert row.last_error == "cancelled by admin"
        assert row.last_finished_at is not None
