"""Only the reviewed deployment-deletion actor may use metered worker cleanup."""

import ast
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[4]


def test_worker_cleanup_allowlist_is_exact_and_not_message_controlled():
    tree = ast.parse((ROOT / "backend/workers/resource_metering.py").read_text())
    assignment = next(
        node
        for node in tree.body
        if isinstance(node, ast.Assign)
        and any(isinstance(item, ast.Name) and item.id == "CLEANUP_ACTORS" for item in node.targets)
    )
    assert isinstance(assignment.value, ast.Call)
    assert ast.literal_eval(assignment.value.args[0]) == {"stop_model_deployment"}
    calls = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "admit_scoped_resources"
    ]
    assert len(calls) == 1
    enforce = next(item.value for item in calls[0].keywords if item.arg == "enforce")
    assert ast.unparse(enforce) == "message.actor_name not in CLEANUP_ACTORS"


def test_cleanup_keeps_the_existing_scoped_deletion_actor_and_access_policy():
    tree = ast.parse((ROOT / "backend/workers/model_deployments.py").read_text())
    stop = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "stop_model_deployment"
    )
    assert any(
        isinstance(item, ast.Name) and item.id == "_with_model_deployment_branch"
        for item in stop.decorator_list
    )
    methods = {
        node.func.attr
        for node in ast.walk(stop)
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
    }
    assert "delete_app" in methods and "get_app_or_none" in methods
    assert not methods.intersection({"create_app", "predict", "configure_auth"})
    policies = json.loads((ROOT / "backend/workers/access_policies.json").read_text())
    assert policies["stop_model_deployment"]["mode"] == "system"


def test_all_deployment_lifecycle_offers_bind_authoritative_tenant():
    tree = ast.parse((ROOT / "backend/workers/model_deployments.py").read_text())
    sender = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "send_model_deployment_message"
    )
    offer = next(
        node
        for node in ast.walk(sender)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "send_with_options"
    )
    tenant = next(item.value for item in offer.keywords if item.arg == "tenant_id")
    assert ast.unparse(tenant) == "str(tenant_id) if tenant_id is not None else None"
    assert any(
        isinstance(node, ast.Assign)
        and ast.unparse(node) == "tenant_id = deployment_tenant_id(deployment_id)"
        for node in sender.body
    )
    scope = next(node for node in sender.body if isinstance(node, ast.With))
    assert ast.unparse(scope.items[0].context_expr) == "tenant_scope(tenant_id)"
    assert offer in list(ast.walk(scope))
