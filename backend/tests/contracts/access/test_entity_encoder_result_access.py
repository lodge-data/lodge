"""Completed resolution results use the current viewer's historical model read floor."""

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
    return [
        (call.lineno, call.func.id)
        for call in ast.walk(node)
        if isinstance(call, ast.Call) and isinstance(call.func, ast.Name)
    ]


@pytest.mark.parametrize(
    "path,function,serialize",
    [
        ("api/admin_entity/resolution_runs.py", "list_resolution_runs", "run_to_read"),
        ("api/admin_entity/resolution_runs.py", "get_resolution_run", "run_to_read"),
        (
            "api/admin_entity/resolution_runs.py",
            "list_resolution_run_candidates",
            "candidate_to_read",
        ),
        (
            "api/admin_entity/resolution_runs.py",
            "list_resolution_run_clusters",
            "_candidate_clusters",
        ),
        (
            "core/agent/ontology_workspace/resolution_reads.py",
            "_list_resolution_runs",
            "_resolution_run_payload",
        ),
        (
            "core/agent/ontology_workspace/resolution_reads.py",
            "_get_resolution_run_detail",
            "_run_detail_payload",
        ),
    ],
)
def test_current_model_read_precedes_every_result_payload(path, function, serialize):
    calls = _calls(path, function)
    guards = sorted(line for line, name in calls if name == "require_resolution_run_model_reads")
    payload = next(line for line, name in calls if name == serialize)
    assert len(guards) == 2 and guards[0] < payload < guards[1]


def test_result_access_uses_current_credential_and_original_source_without_inference_admission():
    calls = {
        name
        for _, name in _calls(
            "modules/ontology/identity_resolution/model_result_access.py",
            "_require_resolution_run_model_reads",
        )
    }
    assert {
        "get_session",
        "assert_governed",
        "agent_principal",
        "get_access_principal",
        "visible_scoped_row_or_none",
        "_model_or_404",
        "require_version",
    } <= calls
    assert not calls & {
        "current_native_model_actor",
        "model_asset_reader",
        "require_serving_intent",
        "ready_entity_encoder_for_deployment",
    }
