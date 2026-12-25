"""Native M2 delegation has one admission, signing, and private preservation path."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[3]


def _tree(path):
    return ast.parse((ROOT / path).read_text())


def _calls(path, function):
    node = next(
        item
        for item in ast.walk(_tree(path))
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name == function
    )
    return [
        (call.lineno, call.func.id if isinstance(call.func, ast.Name) else call.func.attr)
        for call in ast.walk(node)
        if isinstance(call, ast.Call) and isinstance(call.func, (ast.Name, ast.Attribute))
    ]


def test_native_http_proof_is_saved_before_detached_agent_dispatch():
    calls = _calls("api/research/stream.py", "_stream_research")
    prepare = next(line for line, name in calls if name == "prepare_turn_input")
    save = next(line for line, name in calls if name == "save_native_model_admission")
    dispatch = next(line for line, name in calls if name == "build_agent_context")
    assert prepare < save < dispatch


def test_tool_execution_narrows_inherited_http_identity_before_domain_dispatch():
    calls = _calls("core/agent/authorized_tools.py", "execute")
    scope = next(line for line, name in calls if name == "agent_model_admission_scope")
    dispatch = next(line for line, name in calls if name == "execute")
    assert scope < dispatch
    scope_calls = {
        name for _, name in _calls("core/agent/model_admission.py", "agent_model_admission_scope")
    }
    assert {
        "verified_http_caller_scope",
        "native_model_admission_scope",
        "agent_principal",
    } <= scope_calls


def test_only_sync_and_branch_promotion_may_preserve_unchanged_native_policy():
    callers = []
    for path in (ROOT / "modules").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text())):
            if isinstance(node, ast.Call) and any(
                keyword.arg == "preserve_model_delegation"
                and isinstance(keyword.value, ast.Constant)
                and keyword.value.value is True
                for keyword in node.keywords
            ):
                assert isinstance(node.func, ast.Name) and node.func.id == "supersede_contract"
                relative = str(path.relative_to(ROOT))
                callers.append(relative)
                if relative == "modules/project_branches/merge_resolution_contracts.py":
                    sources = next(k.value for k in node.keywords if k.arg == "authority_sources")
                    assert ast.unparse(sources) == "(contract, current)"
    assert sorted(callers) == [
        "modules/ontology/identity_resolution/source_contracts/source_contract_store.py",
        "modules/project_branches/merge_resolution_contracts.py",
    ]


def test_signed_model_admission_is_private_and_uses_its_own_purpose():
    from backend.models.communications.conversations import (
        INTERNAL_MESSAGE_METADATA_KEYS,
        NATIVE_MODEL_ADMISSIONS_KEY,
    )

    assert NATIVE_MODEL_ADMISSIONS_KEY in INTERNAL_MESSAGE_METADATA_KEYS
    signature = {
        name
        for _, name in _calls(
            "modules/ontology/identity_resolution/model_delegation.py", "_signature"
        )
    }
    verification = {
        name
        for _, name in _calls(
            "modules/ontology/identity_resolution/model_delegation.py", "_verified"
        )
    }
    assert {"digest", "dumps"} <= signature
    assert "compare_digest" in verification
    constants = {
        node.value
        for node in ast.walk(_tree("modules/ontology/identity_resolution/model_delegation.py"))
        if isinstance(node, ast.Constant) and isinstance(node.value, bytes)
    }
    assert constants == {b"lodge:m2-model-delegation:v1", b"lodge:m2-native-agent-admission:v1"}


def test_only_verified_auth_and_native_root_boundaries_may_stamp_admission():
    callers = {"stamp_verified_http_caller": [], "seal_native_agent_admission": []}
    narrowing = []
    for path in ROOT.rglob("*.py"):
        if {"tests", "migrations"}.intersection(path.relative_to(ROOT).parts):
            continue
        tree = ast.parse(path.read_text())
        parents = {
            child: parent for parent in ast.walk(tree) for child in ast.iter_child_nodes(parent)
        }
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(
                node.func, (ast.Name, ast.Attribute)
            ):
                continue
            name = node.func.id if isinstance(node.func, ast.Name) else node.func.attr
            if name == "verified_http_caller_scope":
                assert len(node.args) == 1 and isinstance(node.args[0], ast.Constant)
                assert node.args[0].value is None, str(path)
                narrowing.append(str(path.relative_to(ROOT)))
            if name not in callers:
                continue
            ancestor = parents.get(node)
            while ancestor is not None and not isinstance(
                ancestor, (ast.FunctionDef, ast.AsyncFunctionDef)
            ):
                ancestor = parents.get(ancestor)
            callers[name].append((str(path.relative_to(ROOT)), ancestor.name if ancestor else None))
    assert callers == {
        "stamp_verified_http_caller": [
            ("api/auth/dependencies.py", "get_current_user"),
            ("api/auth/dependencies.py", "get_current_user"),
        ],
        "seal_native_agent_admission": [
            ("core/agent/model_admission.py", "save_native_model_admission")
        ],
    }
    assert set(narrowing) == {
        "core/agent/supervised_reads/process_context.py",
        "api/public_apps/scope.py",
        "core/agent/model_admission.py",
        "core/middleware/principal_context.py",
    }
