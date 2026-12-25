"""M2 cache use and worker inference require current governed requester authority."""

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


@pytest.mark.parametrize(
    "path,function,reads",
    [
        ("embedding_lane.py", "_embedding_candidate_result", {"embedding_blocked_candidate_pairs"}),
        (
            "partition_checkpoints.py",
            "process_candidate_partition",
            {"load_candidate_partition", "_candidate_input"},
        ),
    ],
)
def test_requester_guard_precedes_ann_and_both_cache_reads(path, function, reads):
    calls = _calls(f"modules/ontology/identity_resolution/candidates/{path}", function)
    guard = next(line for line, name in calls if name == "require_contract_encoder")
    assert all(guard < line for line, name in calls if name in reads)
    assert reads <= {name for _, name in calls}


def test_pin_and_invocation_share_governed_requester_context():
    path = "modules/ontology/identity_resolution/candidates/model_asset_encoder.py"
    reader = {name for _, name in _calls(path, "model_asset_reader")}
    assert {
        "actor_reader",
        "persisted_actor",
        "require_serving_intent",
        "validate_model_delegation",
        "current_api_key_origin",
        "system_access_active",
    } <= reader
    invoke = {name for _, name in _calls(path, "embed_texts")}
    assert {"model_asset_reader", "admit_inference", "execute_inference"} <= invoke


def test_m2_boundary_refreshes_both_authority_and_orm_state_without_mutating_its_caller():
    tree = ast.parse(
        (
            ROOT / "modules/ontology/identity_resolution/candidates/model_asset_encoder.py"
        ).read_text()
    )
    reader = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "model_asset_reader"
    )
    options = {
        node.func.id: {keyword.arg: ast.literal_eval(keyword.value) for keyword in node.keywords}
        for node in ast.walk(reader)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id in {"actor_reader", "authz_memo_scope"}
    }
    assert options["actor_reader"]["fresh"] is True
    assert options["authz_memo_scope"]["enabled"] is False


def test_entity_inference_passes_its_exact_source_bindings_to_canonical_admission():
    path = ROOT / "modules/ontology/identity_resolution/candidates/model_asset_encoder.py"
    tree = ast.parse(path.read_text())
    invoke = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name == "embed_texts"
    )
    admission = next(
        node
        for node in ast.walk(invoke)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "admit_inference"
    )
    refs = next(keyword.value for keyword in admission.keywords if keyword.arg == "source_refs")
    assert isinstance(refs, ast.Name) and refs.id == "references"


@pytest.mark.parametrize(
    "path,function,record",
    [
        ("runs/run_requests.py", "create_queued_resolution_run", "EntityResolutionRun"),
        (
            "embedding_reconcile_admin.py",
            "create_queued_embedding_reconcile",
            "EntityEmbeddingReconcileRun",
        ),
    ],
)
def test_native_requester_is_stamped_before_m2_job_admission(path, function, record):
    calls = _calls(f"modules/ontology/identity_resolution/{path}", function)
    receipt = next(line for line, name in calls if name == "contract_requester_authority")
    create = next(line for line, name in calls if name == record)
    assert receipt < create
