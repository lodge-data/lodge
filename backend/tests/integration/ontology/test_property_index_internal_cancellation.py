"""Cancellation checkpoints inside detached property-index page writes."""

from __future__ import annotations

import time
from contextlib import contextmanager
from typing import Any

import pytest
from sqlmodel import Session

import backend.modules.ontology.tabular_mapping.materialization.postprocessing as postprocessing
import backend.modules.ontology.tabular_mapping.property_index_telemetry as telemetry_module
import backend.workers.runtime as worker_runtime
import backend.workers.tabular_property_index as property_index_worker
from backend.core.runtime import Claimed, claim_run
from backend.models.projects.projects import Project
from backend.models.tables.tabular_property_index import TabularOntologyPropertyIndexRun
from backend.modules.ontology.tabular_mapping.property_index_runs import (
    PROPERTY_INDEX_RUN_KIND,
    PropertyIndexCancelled,
    schedule_property_index_run,
)
from backend.tests.unit.tabular.test_tabular_property_index_runs import _graph_run
from backend.workers.tabular_property_index import execute_property_index_run

pytestmark = pytest.mark.integration


class _CancelBeforeExistingLane:
    def __init__(self) -> None:
        self.checks = 0

    def check(self) -> None:
        self.checks += 1
        if self.checks == 4:
            raise RuntimeError("lease deadline reached inside index page")

    def prepare_terminalization(self) -> None:
        raise AssertionError("cancelled run must not terminalize successfully")


class _ActorLease:
    def check(self) -> None:
        return None

    def prepare_terminalization(self) -> None:
        return None


@contextmanager
def _actor_lease(*_args: object, **_kwargs: object):
    yield _ActorLease()


def test_lease_deadline_stops_between_internal_index_chunks(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph_run, _ = _graph_run(db_session, project, entity_count=2, existing_count=1)
    run = schedule_property_index_run(db_session, materialization_run=graph_run)
    db_session.commit()
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(property_index_worker, "progress_session", session_factory)
    lanes: list[str] = []

    def record_lane(_session: Session, **_kwargs: Any) -> int:
        lanes.append("new")
        return 0

    monkeypatch.setattr(postprocessing, "sync_property_values_for_new_entity_ids", record_lane)
    monkeypatch.setattr(
        postprocessing,
        "sync_property_values_for_entity_ids",
        lambda *_args, **_kwargs: lanes.append("existing") or 0,
    )

    lease = _CancelBeforeExistingLane()
    with pytest.raises(RuntimeError, match="inside index page"):
        execute_property_index_run(
            run_id=run.id,
            lease=lease,  # type: ignore[arg-type]
            lease_token=claim.lease_token,  # type: ignore[arg-type]
        )

    assert lanes == ["new"]
    assert lease.checks == 4


def test_early_run_load_failure_preserves_persisted_retry_progress(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph_run, _ = _graph_run(db_session, project, entity_count=3)
    run = schedule_property_index_run(db_session, materialization_run=graph_run)
    run.rows_processed = 1
    run.work_units_done = 1
    run.telemetry = {"calls": {"load_entity_page": 7}}
    db_session.add(run)
    db_session.commit()
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    progress_calls = 0

    @contextmanager
    def fail_before_session_acquisition():
        raise RuntimeError("work pool unavailable before load")
        yield  # pragma: no cover

    @contextmanager
    def reject_progress_write():
        nonlocal progress_calls
        progress_calls += 1
        yield db_session

    monkeypatch.setattr(worker_runtime, "get_session", fail_before_session_acquisition)
    monkeypatch.setattr(property_index_worker, "progress_session", reject_progress_write)

    with pytest.raises(RuntimeError, match="before load"):
        execute_property_index_run(
            run_id=run.id,
            lease=_CancelBeforeExistingLane(),  # type: ignore[arg-type]
            lease_token=claim.lease_token,  # type: ignore[arg-type]
        )

    db_session.expire_all()
    preserved = db_session.get(TabularOntologyPropertyIndexRun, run.id)
    assert preserved is not None
    assert preserved.rows_processed == 1
    assert preserved.work_units_done == 1
    assert preserved.work_units_total == 3
    assert preserved.telemetry == {"calls": {"load_entity_page": 7}}
    assert progress_calls == 0


@pytest.mark.parametrize(
    ("failure", "expected_status", "terminal_stage"),
    [
        (
            RuntimeError("typed property write failed"),
            "failed",
            "terminal_failure_transition",
        ),
        (PropertyIndexCancelled(), "cancelled", "terminal_cancel_transition"),
    ],
)
def test_actor_terminal_failure_and_cancel_measure_durable_database_transition(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    failure: Exception,
    expected_status: str,
    terminal_stage: str,
) -> None:
    import backend.core.runtime as core_runtime

    graph_run, _ = _graph_run(db_session, project, entity_count=1)
    run = schedule_property_index_run(db_session, materialization_run=graph_run)
    db_session.commit()
    monkeypatch.setattr(worker_runtime, "refresh_settings_overrides", lambda: None)
    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(core_runtime, "run_lease", _actor_lease)

    def fail_work(**_kwargs: object) -> None:
        raise failure

    monkeypatch.setattr(property_index_worker, "execute_property_index_run", fail_work)

    if expected_status == "failed":
        with pytest.raises(RuntimeError, match="typed property write failed"):
            property_index_worker.run_tabular_property_index_actor.fn(str(run.id))
    else:
        property_index_worker.run_tabular_property_index_actor.fn(str(run.id))

    db_session.expire_all()
    terminal = db_session.get(TabularOntologyPropertyIndexRun, run.id)
    assert terminal is not None
    assert terminal.status == expected_status
    assert terminal.telemetry["calls"][terminal_stage] == 1
    assert terminal.telemetry["db_calls"][terminal_stage] >= 1
    assert terminal.telemetry["seconds"][terminal_stage] > 0


def test_transient_active_telemetry_failure_does_not_fail_healthy_indexing(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    graph_run, _ = _graph_run(db_session, project, entity_count=1)
    run = schedule_property_index_run(db_session, materialization_run=graph_run)
    db_session.commit()
    claim = claim_run(db_session, PROPERTY_INDEX_RUN_KIND, run.id)
    assert isinstance(claim, Claimed)
    db_session.commit()
    real_telemetry = telemetry_module.PropertyIndexTelemetry
    real_index = postprocessing.index_materialized_entity_properties

    def telemetry_with_broken_publisher(*, active_publisher: Any) -> Any:
        def fail_publication(_payload: object) -> None:
            raise RuntimeError("temporary progress connection failure")

        return real_telemetry(
            active_publisher=fail_publication,
            sample_seconds=0.005,
            publish_seconds=0.005,
        )

    def slow_index(*args: Any, **kwargs: Any) -> None:
        time.sleep(0.03)
        real_index(*args, **kwargs)

    monkeypatch.setattr(worker_runtime, "get_session", session_factory)
    monkeypatch.setattr(property_index_worker, "progress_session", session_factory)
    monkeypatch.setattr(telemetry_module, "PropertyIndexTelemetry", telemetry_with_broken_publisher)
    monkeypatch.setattr(postprocessing, "index_materialized_entity_properties", slow_index)

    execute_property_index_run(
        run_id=run.id,
        lease=_ActorLease(),  # type: ignore[arg-type]
        lease_token=claim.lease_token,  # type: ignore[arg-type]
    )

    db_session.expire_all()
    completed = db_session.get(TabularOntologyPropertyIndexRun, run.id)
    assert completed is not None
    assert completed.status == "completed"
    assert completed.telemetry["publication"]["failed_calls"] >= 1
    assert "temporary progress connection failure" in (
        completed.telemetry["publication"]["last_error"]
    )
