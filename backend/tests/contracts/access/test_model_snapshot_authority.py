"""Model execution and stored disclosures share one signed source-floor boundary."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[3]


def _calls(path, function):
    tree = ast.parse((ROOT / path).read_text())
    node = next(
        item
        for item in ast.walk(tree)
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == function
    )
    return sorted(
        (call.lineno, call.func.id)
        for call in ast.walk(node)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
    )


def test_model_snapshot_signer_is_the_only_runtime_database_boundary():
    authority = ROOT / "modules/modeling/snapshot_access.py"
    violations = []
    for path in ROOT.rglob("*.py"):
        if path == authority or {"migrations", "tests"}.intersection(path.relative_to(ROOT).parts):
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if (
                isinstance(node, ast.Constant)
                and isinstance(node.value, str)
                and any(
                    token in node.value
                    for token in ("lodge-db:model-snapshot", "lodge_model_snapshot_command")
                )
            ):
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not violations, violations


@pytest.mark.parametrize(
    "path,function,guard,consumer",
    [
        ("workers/modeling.py", "submit_model_run", "prepare_run_inputs", "stage_run_inputs"),
        (
            "workers/model_run_self_hosted.py",
            "submit_self_hosted_run",
            "prepare_run_inputs",
            "stage_self_hosted_inputs",
        ),
        (
            "modules/modeling/artifact_versions.py",
            "record_bundle_version",
            "capture_version",
            "create_version_card",
        ),
        ("modules/modeling/tracking.py", "tracking_for_runs", "require_run", "run_series"),
        ("api/modeling/run_log_routes.py", "get_model_run_log", "require_run", "run_output_key"),
    ],
)
def test_original_model_evidence_precedes_each_content_consumer(path, function, guard, consumer):
    calls = _calls(path, function)
    assert min(line for line, name in calls if name == guard) < min(
        line for line, name in calls if name == consumer
    )


def test_archive_snapshots_require_export_at_the_canonical_model_boundary():
    tree = ast.parse((ROOT / "modules/library/transfers/model_access.py").read_text())
    function = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "require_snapshot"
    )
    calls = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "guard"
    ]
    assert len(calls) == 1
    assert any(
        arg.arg == "operation"
        and isinstance(arg.value, ast.Constant)
        and arg.value.value == "export"
        for arg in calls[0].keywords
    )
