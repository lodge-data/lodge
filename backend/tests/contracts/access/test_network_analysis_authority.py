"""Viewer metric authority has one signed runtime boundary and no public storage."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[3]
AUTHORITY = ROOT / "core/network/projections/viewer_analysis_authority.py"


def test_runtime_metric_storage_and_signing_have_one_boundary():
    violations = []
    protected = (
        "lodge-db:network-analysis",
        "lodge_network_analysis_command",
        "lodge_private.network_analysis_",
    )
    for path in ROOT.rglob("*.py"):
        if path == AUTHORITY or {"migrations", "tests"}.intersection(path.relative_to(ROOT).parts):
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if any(token in node.value for token in protected):
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not violations, "Metric authority must use viewer_analysis_authority: " + ", ".join(
        violations
    )


def test_publication_requires_a_worker_and_a_durable_generation():
    functions = {
        node.name: node
        for node in ast.parse(AUTHORITY.read_text()).body
        if isinstance(node, ast.FunctionDef)
    }
    for name in ("store_analysis_rows", "complete_analysis"):
        calls = [node for node in ast.walk(functions[name]) if isinstance(node, ast.Call)]
        assert any(
            isinstance(call.func, ast.Name) and call.func.id == "_generation" for call in calls
        )
        commands = [
            call for call in calls if isinstance(call.func, ast.Name) and call.func.id == "_command"
        ]
        assert len(commands) == 1
        assert any(
            keyword.arg == "worker"
            and isinstance(keyword.value, ast.Constant)
            and keyword.value.value is True
            for keyword in commands[0].keywords
        )
    worker_source = ast.get_source_segment(AUTHORITY.read_text(), functions["_worker"])
    assert "system_access_active" in worker_source and "in_http_request" in worker_source
