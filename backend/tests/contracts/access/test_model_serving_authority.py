"""Serving receipts and pre-publication floors have one canonical authority."""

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
        if isinstance(item, ast.FunctionDef) and item.name == function
    )
    return sorted(
        (call.lineno, call.func.id if isinstance(call.func, ast.Name) else call.func.attr)
        for call in ast.walk(node)
        if isinstance(call, ast.Call) and isinstance(call.func, (ast.Name, ast.Attribute))
    )


def test_serving_intents_have_one_runtime_signing_boundary():
    authority = ROOT / "modules/modeling/serving_intents.py"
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
                    for token in (
                        "lodge-db:model-serving-intent",
                        "lodge_model_serving_intent",
                        "lodge_private.model_serving_intents",
                    )
                )
            ):
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not violations, violations


def test_saved_response_checks_before_and_after_complete_storage_disclosure():
    calls = _calls("modules/modeling/inference_response.py", "read_saved_response")
    reads = [line for line, name in calls if name == "_read_payload"]
    guards = [line for line, name in calls if name == "require_serving_intent"]
    assert len(reads) == 1 and len(guards) == 2
    assert guards[0] < reads[0] < guards[1]


def test_exact_output_is_sealed_before_the_completion_commit():
    calls = _calls("modules/modeling/inference.py", "_execute_inference")
    seal = next(line for line, name in calls if name == "seal_inference_result")
    completion_commit = min(line for line, name in calls if name == "commit" and line > seal)
    response = max(line for line, name in calls if name == "_request_response")
    assert seal < completion_commit < response


def test_runner_claim_checks_original_authority_around_complete_input_read():
    calls = _calls("modules/modeling/runner_inference.py", "claim_inference")
    storage = next(line for line, name in calls if name == "get_object_storage")
    guards = [line for line, name in calls if name == "_reader"]
    capture = [line for line, name in calls if name == "inference_use_scope"]
    assert len(guards) == 1 and len(capture) == 1 and guards[0] < storage < capture[0]
    assert any(name == "actor_reader" and storage < line < capture[0] for line, name in calls)
    reader = _calls("modules/modeling/runner_inference.py", "_reader")
    assert {name for _, name in reader} >= {"actor_reader", "require_serving_intent"}


def test_azure_fallback_rechecks_authority_after_local_routing_before_provider_call():
    calls = _calls("modules/modeling/inference.py", "_execute_inference")
    local = next(line for line, name in calls if name == "try_runner_inference")
    guard = next(line for line, name in calls if name == "require_azure_fallback")
    provider = next(line for line, name in calls if name == "predict")
    assert local < guard < provider


def test_encoder_default_and_explicit_pin_share_the_version_authority():
    path = "modules/ontology/identity_resolution/entity_encoder_models.py"
    for function in ("_ready_encoder_for_model", "ready_entity_encoder_for_deployment"):
        assert "_ready_encoder_for_release" in {name for _, name in _calls(path, function)}
    pin_calls = {name for _, name in _calls(path, "ready_entity_encoder_for_deployment")}
    assert "_ready_encoder_for_model" not in pin_calls
    shared_calls = _calls(path, "_ready_encoder_for_release")
    source = next(line for line, name in shared_calls if name == "require_version")
    result = next(line for line, name in shared_calls if name == "ReadyEntityEncoder")
    assert source < result


@pytest.mark.parametrize(
    "path,function,publish",
    [
        ("core/tables/transactions/commits.py", "commit_snapshot", "_advance_branch_head"),
        ("core/tables/transactions/iceberg_commits.py", "commit_iceberg", "iceberg_overwrite"),
        ("core/tables/transactions/iceberg_commits.py", "commit_iceberg", "_advance_branch_head"),
    ],
)
def test_prediction_floor_precedes_every_snapshot_publication(path, function, publish):
    calls = _calls(path, function)
    floor = next(line for line, name in calls if name == "protect_model_table_snapshot")
    assert floor < min(line for line, name in calls if name == publish)


@pytest.mark.parametrize(
    "path,function",
    [
        ("modules/modeling/inference_routing.py", "require_azure_fallback"),
        ("modules/modeling/runner_inference.py", "claim_inference"),
    ],
)
def test_actual_handoff_commits_while_its_current_source_fence_is_held(path, function):
    tree = ast.parse((ROOT / path).read_text())
    node = next(
        item
        for item in ast.walk(tree)
        if isinstance(item, ast.FunctionDef) and item.name == function
    )
    scopes = [
        item
        for item in ast.walk(node)
        if isinstance(item, ast.With)
        and any(
            isinstance(entry.context_expr, ast.Call)
            and isinstance(entry.context_expr.func, ast.Name)
            and entry.context_expr.func.id == "inference_use_scope"
            for entry in item.items
        )
    ]
    assert len(scopes) == 1
    assert any(
        isinstance(item, ast.Call)
        and isinstance(item.func, ast.Attribute)
        and item.func.attr == "commit"
        for item in ast.walk(scopes[0])
    )
    assert any(name == "flush" and line < scopes[0].lineno for line, name in _calls(path, function))


def test_producer_capture_has_no_caller_commit_and_only_two_owned_handoff_callers():
    path = "modules/modeling/serving_intents.py"
    calls = _calls(path, "inference_use_scope")
    assert {name for _, name in calls} >= {
        "version_evidence_scope",
        "_authorize_reader",
        "_command",
    }
    assert not {name for _, name in calls} & {"commit", "flush"}
    callers = set()
    for source in ROOT.rglob("*.py"):
        if {"migrations", "tests"}.intersection(source.relative_to(ROOT).parts):
            continue
        tree = ast.parse(source.read_text())
        for function in ast.walk(tree):
            if isinstance(function, ast.FunctionDef) and any(
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "inference_use_scope"
                for node in ast.walk(function)
            ):
                callers.add((str(source.relative_to(ROOT)), function.name))
    assert callers == {
        ("modules/modeling/inference_routing.py", "require_azure_fallback"),
        ("modules/modeling/runner_inference.py", "claim_inference"),
    }
