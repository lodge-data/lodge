"""One signed boundary owns immutable pipeline evidence and producer-only floors."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[3]
RUNTIME = ROOT / "modules/managed_pipelines/runtime"


def test_snapshot_signing_and_receipt_storage_have_one_runtime_boundary():
    authority = RUNTIME / "snapshot_access.py"
    violations = []
    protected = (
        "lodge-db:pipeline-snapshot",
        "lodge_capture_pipeline_snapshot",
        "lodge_pipeline_snapshot_context",
    )
    for path in ROOT.rglob("*.py"):
        if path == authority or {"migrations", "tests"}.intersection(path.relative_to(ROOT).parts):
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Constant) and isinstance(node.value, str):
                if any(token in node.value for token in protected):
                    violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not violations, "Pipeline snapshots must use snapshot_access: " + ", ".join(violations)


def test_generic_output_discovery_cannot_reclassify_an_existing_asset():
    for path in (
        RUNTIME / "snapshot_capture.py",
        ROOT / "modules/managed_pipelines/runs/node_dispatch.py",
    ):
        calls = [
            node for node in ast.walk(ast.parse(path.read_text())) if isinstance(node, ast.Call)
        ]
        assert not any(
            isinstance(call.func, ast.Name)
            and call.func.id
            in {
                "protect_produced_artifact",
                "protect_conversation_artifact",
                "record_workflow_output_lineage_edge",
            }
            for call in calls
        ), "Canonical artifact floors belong at the actual content producer"


def test_provenance_content_gateway_retains_pipeline_inputs_once_per_operation():
    path = ROOT / "modules/provenance/mutation_gateway.py"
    function = next(
        node
        for node in ast.parse(path.read_text()).body
        if isinstance(node, ast.FunctionDef) and node.name == "replace_current_unit_provenance"
    )
    calls = [node for node in ast.walk(function) if isinstance(node, ast.Call)]
    assert (
        sum(
            isinstance(call.func, ast.Name) and call.func.id == "protect_conversation_artifact"
            for call in calls
        )
        == 1
    )
