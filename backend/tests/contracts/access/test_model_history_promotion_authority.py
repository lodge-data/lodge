"""Only the leased merge worker may carry original model receipts into Main."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[3]


def test_model_history_promotion_has_one_runtime_signing_boundary():
    authority = ROOT / "modules/modeling/history_promotion.py"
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
                        "lodge-db:model-history-promotion",
                        "lodge_promote_model_snapshot",
                    )
                )
            ):
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert not violations, violations


def test_canonical_merge_wraps_every_model_history_write_in_the_receipt_boundary():
    source = ROOT / "modules/project_branches/merge_model_versions.py"
    function = next(
        node
        for node in ast.parse(source.read_text()).body
        if isinstance(node, ast.FunctionDef) and node.name == "promote_model_versions"
    )
    assert len(function.body) == 1
    boundary = function.body[0]
    assert isinstance(boundary, ast.With)
    command = boundary.items[0].context_expr
    assert isinstance(command, ast.Call) and isinstance(command.func, ast.Name)
    assert command.func.id == "promote_model_history"
