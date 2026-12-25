"""The mapping step waits for an in-flight ontology build of its mapping."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace
from typing import Any

import pytest

import backend.modules.managed_pipelines.apply_mapping_runtime as runtime
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun

NOW = datetime(2026, 10, 18, 12, 0, tzinfo=timezone.utc)


class _Session:
    def __init__(self, rows: dict[Any, Any] | None = None) -> None:
        self.rows = rows or {}
        self.added: list[Any] = []

    def get(self, model: type, row_id: uuid.UUID) -> Any:
        return self.rows.get((model, row_id))

    def add(self, row: Any) -> None:
        self.added.append(row)

    def flush(self) -> None:
        return None


def _node(**overrides: Any) -> SimpleNamespace:
    base: dict[str, Any] = {
        "status": "pending",
        "started_at": None,
        "completed_at": None,
        "counts": {},
        "attempt_count": 1,
        "output_assets": [],
    }
    base.update(overrides)
    return SimpleNamespace(**base)


def test_the_step_waits_instead_of_building_alongside_an_active_build(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    build = SimpleNamespace(id=uuid.uuid4(), created_at=None)
    monkeypatch.setattr(runtime, "_input_tables", lambda *a, **k: ["table"])
    monkeypatch.setattr(runtime, "_active_materialization_run", lambda *a, **k: build)
    monkeypatch.setattr(
        runtime, "apply_tables", lambda *a, **k: pytest.fail("must not apply while a build runs")
    )
    node = _node()

    runtime.dispatch_apply_mapping_node(
        _Session(),  # type: ignore[arg-type]
        project=SimpleNamespace(),  # type: ignore[arg-type]
        definition_node=SimpleNamespace(config={}, dependencies=[]),  # type: ignore[arg-type]
        run_node=node,  # type: ignore[arg-type]
        run_nodes={},
        actor_id=None,
        now=datetime.now(timezone.utc),
    )

    assert node.status == "running"
    assert runtime.is_waiting_for_materialization(node)
    assert node.counts["materialization_run_id"] == str(build.id)


def test_a_waiting_step_stays_while_the_build_is_active_and_is_released_after() -> None:
    build = SimpleNamespace(id=uuid.uuid4(), status="running", created_at=NOW)
    session = _Session({(TabularOntologyMaterializationRun, build.id): build})
    node = _node(
        status="running",
        attempt_count=2,
        counts={"phase": runtime.WAITING_PHASE, "materialization_run_id": str(build.id)},
    )

    assert not runtime.resume_when_materialization_done(session, node, NOW)  # type: ignore[arg-type]
    assert node.status == "running"

    build.status = "completed"
    assert runtime.resume_when_materialization_done(session, node, NOW)  # type: ignore[arg-type]
    assert node.status == "pending"
    assert node.counts == {}
    # Waiting is not an attempt.
    assert node.attempt_count == 1


def test_a_build_that_disappeared_releases_the_step() -> None:
    node = _node(
        status="running",
        counts={"phase": runtime.WAITING_PHASE, "materialization_run_id": str(uuid.uuid4())},
    )
    assert runtime.resume_when_materialization_done(_Session(), node, NOW)  # type: ignore[arg-type]
    assert node.status == "pending"


def test_a_step_stops_waiting_on_a_build_that_looks_stalled() -> None:
    stale = SimpleNamespace(
        id=uuid.uuid4(), status="running", created_at=datetime(2026, 10, 16, tzinfo=timezone.utc)
    )
    session = _Session({(TabularOntologyMaterializationRun, stale.id): stale})
    node = _node(
        status="running",
        counts={"phase": runtime.WAITING_PHASE, "materialization_run_id": str(stale.id)},
    )
    assert runtime.resume_when_materialization_done(session, node, NOW)  # type: ignore[arg-type]
    assert node.status == "failed"
    assert "looks stalled" in node.error_samples[-1]["message"]
