"""One governed connection owns node writes, snapshot admission, and rollback."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[3]


def test_public_advance_requires_governed_connection_before_execution():
    tree = ast.parse((ROOT / "modules/managed_pipelines/runs/execution_entrypoints.py").read_text())
    advance = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "advance_pipeline_run"
    )
    calls = [
        node
        for node in ast.walk(advance)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
    ]
    guard = next(node for node in calls if node.func.id == "assert_governed")
    dispatches = [node for node in calls if node.func.id == "_advance_pipeline_run"]
    assert dispatches and all(guard.lineno < node.lineno for node in dispatches)


def test_control_entrypoints_queue_and_worker_uses_runtime_transaction():
    for relative in (
        "modules/managed_pipelines/dispatch/scheduler.py",
        "modules/managed_pipelines/dispatch/triggers.py",
        "modules/managed_pipelines/dispatch/connector_events.py",
        "workers/connectors/progress.py",
        "workers/scheduler.py",
    ):
        tree = ast.parse((ROOT / relative).read_text())
        calls = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
        ]
        assert any(node.func.id == "queue_pipeline_advance" for node in calls), relative
        assert not any(
            node.func.id in {"advance_pipeline_run", "advance_pipeline_run_fn"} for node in calls
        ), relative
        for node in calls:
            if node.func.id == "start_pipeline_run_fn":
                assert any(
                    key.arg == "advance_immediately"
                    and isinstance(key.value, ast.Constant)
                    and key.value.value is False
                    for key in node.keywords
                )
    worker = (ROOT / "workers/managed_pipelines.py").read_text()
    assert "with pipeline_execution_session(parsed_run_id) as session:" in worker
    bootstrap = (ROOT / "workers/pipeline_session.py").read_text()
    assert "assert_governed(session)" in bootstrap
    assert "principal_scope(AccessPrincipal(" in bootstrap
    assert "SET ROLE" not in bootstrap


def test_api_and_agent_kickoffs_cannot_bypass_the_exclusive_worker():
    for relative in (
        "api/managed_pipelines/runs.py",
        "api/managed_pipelines/external_triggers.py",
        "api/managed_pipelines/backfills.py",
        "modules/managed_pipelines/trigger_events.py",
        "modules/managed_pipelines/connector_pipelines/reruns.py",
        "core/agent/workflow_automation/tool_control_run_mixin.py",
        "core/agent/workflow_automation/generation_core.py",
    ):
        tree = ast.parse((ROOT / relative).read_text())
        starts = [
            node
            for node in ast.walk(tree)
            if isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "start_pipeline_run"
        ]
        assert starts, relative
        for start in starts:
            assert any(
                key.arg == "advance_immediately"
                and isinstance(key.value, ast.Constant)
                and key.value.value is False
                for key in start.keywords
            ), relative
