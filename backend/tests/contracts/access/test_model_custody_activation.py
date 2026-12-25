"""Every receipt-bearing vector/checkpoint writer keeps the runtime activation fence."""

import ast
from pathlib import Path

import pytest

from backend.core.project_branches.contract import BRANCH_HISTORY_TABLES, LAYERED_TABLES

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[3]


def test_vector_receipt_references_remain_original_branch_history():
    vector = LAYERED_TABLES["entity_embeddings"]
    assert vector.promotion_targets == ("entity_id",)
    assert vector.target_fks["inference_request_id"] == "model_inference_requests"
    assert "model_inference_requests" in BRANCH_HISTORY_TABLES


def _function(module, name):
    return next(
        node
        for node in ast.walk(ast.parse((ROOT / module).read_text()))
        if isinstance(node, ast.FunctionDef) and node.name == name
    )


def _calls(node, name):
    return [
        call.lineno
        for call in ast.walk(node)
        if isinstance(call, ast.Call)
        and isinstance(call.func, (ast.Name, ast.Attribute))
        and (call.func.id if isinstance(call.func, ast.Name) else call.func.attr) == name
    ]


def test_protected_vector_guards_precede_callback_and_direct_copy_publication():
    module = "modules/ontology/identity_resolution/candidates/embedding_refresh.py"
    refresh = _function(module, "refresh_entity_embeddings")
    assert max(_calls(refresh, "require_entity_encoder_custody")) < min(_calls(refresh, "execute"))
    assert max(_calls(refresh, "require_entity_encoder_custody")) < min(
        _calls(refresh, "embed_texts_adaptively")
    )
    direct = _function(module, "_postgres_binary_upsert_embeddings")
    assert max(_calls(direct, "require_entity_encoder_custody")) < min(_calls(direct, "connection"))


def test_both_protected_checkpoint_kinds_gate_before_any_manifest_or_blob_lookup():
    save = _function("modules/ontology/identity_resolution/durable_checkpoints.py", "save")
    guard = next(
        node
        for node in ast.walk(save)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "kind"
        and isinstance(node.test.comparators[0], ast.Set)
    )
    assert {node.id for node in guard.test.comparators[0].elts} == {
        "CHECKPOINT_MODEL_INPUT",
        "CHECKPOINT_MODEL_INPUT_USE",
    }
    assert _calls(guard, "require_entity_encoder_custody")
    assert max(_calls(guard, "require_entity_encoder_custody")) < min(_calls(save, "_manifest"))
    assert max(_calls(guard, "require_entity_encoder_custody")) < min(_calls(save, "put"))
