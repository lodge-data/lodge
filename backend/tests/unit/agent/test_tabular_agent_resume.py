"""Durable resolver checkpoints preserve evidence and stop on cancellation."""

import copy
import re
import uuid
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from sqlmodel import Session, select

from backend.core.ontology.tabular import agent
from backend.models.pipelines.pipeline_runs import PipelineRun
from backend.modules.asset_graph.runtime.deadline import GraphExecutionCancelled


@pytest.fixture
def resolver(db_session, project, monkeypatch):
    calls = []
    control = SimpleNamespace(error=False, cancel=False)

    class Execution:
        def check(self):
            if control.cancel:
                raise GraphExecutionCancelled("cancelled by operator")

        def guard(self, session):
            self.check()

    class Loop:
        unfunded_input_tokens = 0
        unfunded_output_tokens = 0
        unfunded_cached_input_tokens = 0

        def __init__(self, **kwargs):
            pass

        async def run(self, messages):
            keys = re.findall(r"\(row_key: ([^)]+)\)", messages[0]["content"])
            calls.append(keys)
            if control.error:
                yield SimpleNamespace(
                    type="tool_result",
                    data={"is_error": True, "result": {"error": "commit rejected"}},
                )
                return
            for key in keys:
                yield SimpleNamespace(
                    type="tool_result",
                    data={
                        "result": {
                            "status": "reused",
                            "entity_id": str(uuid.uuid5(uuid.NAMESPACE_URL, key)),
                            "contribution_key": f"evidence:{key}",
                        }
                    },
                )

    @contextmanager
    def sessions():
        with Session(
            bind=db_session.connection(), join_transaction_mode="create_savepoint"
        ) as session:
            yield session

    monkeypatch.setattr(agent, "AgentLoop", Loop)
    monkeypatch.setattr(agent, "effective_ontology_schema", lambda *a, **kw: None)
    for name in ("SearchRegistryTool", "GetEntityProfileTool", "CommitTabularEntityTool"):
        monkeypatch.setattr(agent, name, lambda *a, **kw: object())
    monkeypatch.setattr("backend.core.ops.spend_gate.make_spend_gate", lambda *a, **kw: None)
    monkeypatch.setattr("backend.core.ops.token_usage.record_usage_background", lambda **kw: None)
    table_id = uuid.uuid4()
    rows = [
        {
            "row_key": str(i),
            "content": f"Name {i}",
            "locator": {
                "transaction_id": "snapshot-A",
                "position": i,
            },
        }
        for i in range(15)
    ]

    async def run(source=None, **kwargs):
        return await agent.resolve_tabular_rows(
            client=SimpleNamespace(api_key="unused"),
            model="test-model",
            embedder=SimpleNamespace(dimension=lambda: 2),
            vectors=SimpleNamespace(ensure_collection=AsyncMock()),
            session_factory=sessions,
            project_id=project.id,
            datatable_id=table_id,
            tenant_id=project.tenant_id,
            rows=rows if source is None else source,
            execution=Execution(),
            **kwargs,
        )

    def saved():
        db_session.expire_all()
        return db_session.exec(
            select(PipelineRun).where(PipelineRun.project_id == project.id)
        ).all()

    return SimpleNamespace(run=run, rows=rows, calls=calls, control=control, saved=saved)


def interrupt_after_batch(*args):
    raise GraphExecutionCancelled("interrupted after durable batch")


async def test_resume_restores_prefix_contribution_evidence(resolver):
    with pytest.raises(GraphExecutionCancelled):
        await resolver.run(on_progress=interrupt_after_batch)
    before = resolver.saved()[0]
    assert before.last_checkpoint["next_index"] == 10
    assert before.last_checkpoint["tabular_totals"]["contribution_keys"] == [
        f"evidence:{i}" for i in range(10)
    ]
    previous_id = before.id
    result = await resolver.run()
    assert result["run_id"] == str(previous_id)
    assert resolver.calls == [[str(i) for i in range(10)], [str(i) for i in range(10, 15)]]
    assert result["contribution_keys"] == [f"evidence:{i}" for i in range(15)]
    assert result["reused"] == 15
    assert resolver.saved()[0].status == "complete"


@pytest.mark.parametrize("changed", ["content", "transaction"])
async def test_changed_snapshot_does_not_resume_previous_prefix(resolver, changed):
    with pytest.raises(GraphExecutionCancelled):
        await resolver.run(on_progress=interrupt_after_batch)
    previous_id = resolver.saved()[0].id
    rows = copy.deepcopy(resolver.rows)
    if changed == "content":
        rows[0]["content"] = "Changed name"
    else:
        for row in rows:
            row["locator"]["transaction_id"] = "snapshot-B"
    result = await resolver.run(rows)
    assert result["run_id"] != str(previous_id)
    assert resolver.calls[1] == [str(i) for i in range(10)]
    assert result["reused"] == 15
    assert len(resolver.saved()) == 2


async def test_cancellation_inside_event_loop_escapes_failed_batch_handler(resolver, monkeypatch):
    original = agent.AgentLoop.run

    async def cancelled(self, messages):
        async for event in original(self, messages):
            resolver.control.cancel = True
            yield event

    monkeypatch.setattr(agent.AgentLoop, "run", cancelled)
    with pytest.raises(GraphExecutionCancelled, match="cancelled by operator"):
        await resolver.run()
    saved = resolver.saved()[0]
    assert saved.status == "running"
    assert not (saved.last_checkpoint or {}).get("next_index")
    assert saved.failed_items == 0
    assert len(resolver.calls) == 1


async def test_tool_error_records_partial_run_and_replays_failed_prefix(resolver):
    resolver.control.error = True
    failed = await resolver.run()
    assert len(failed["failed_batches"]) == 2
    assert "commit rejected" in failed["failed_batches"][0]["error"]
    assert resolver.saved()[0].status == "partial"
    resolver.control.error = False
    resolver.calls.clear()
    repaired = await resolver.run()
    assert repaired["run_id"] == failed["run_id"]
    assert resolver.calls[0] == [str(i) for i in range(10)]
    assert repaired["failed_batches"] == []
    assert repaired["reused"] == 15
