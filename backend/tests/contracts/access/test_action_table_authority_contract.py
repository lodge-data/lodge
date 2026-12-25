"""Action tables retain source authority at their actual content writer."""

import ast
from pathlib import Path

import pytest

pytestmark = pytest.mark.contract
ROOT = Path(__file__).resolve().parents[3]
AUTHORITY = ROOT / "modules/ontology/operations/function_tables.py"


def test_action_table_signing_has_one_runtime_boundary():
    tokens = {
        "lodge-db:action-table",
        "lodge_action_table_context",
        "lodge_protect_action_table",
    }
    found = set()
    violations = []
    for path in ROOT.rglob("*.py"):
        if {"migrations", "tests"}.intersection(path.relative_to(ROOT).parts):
            continue
        for node in ast.walk(ast.parse(path.read_text())):
            if not isinstance(node, ast.Constant) or not isinstance(node.value, str):
                continue
            matched = {token for token in tokens if token in node.value}
            if path == AUTHORITY:
                found.update(matched)
            elif matched:
                violations.append(f"{path.relative_to(ROOT)}:{node.lineno}")
    assert found == tokens
    assert not violations, "Action table evidence must use its writer: " + ", ".join(violations)


def test_action_table_ingestion_retains_floors_before_writing_rows():
    module = ast.parse(AUTHORITY.read_text())
    function = next(
        node
        for node in module.body
        if isinstance(node, ast.FunctionDef) and node.name == "materialize_action_tables"
    )
    creates = [
        node
        for node in ast.walk(function)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Name)
        and node.func.id == "create_table_from_dataframe"
    ]
    assert len(creates) == 1
    options = {keyword.arg: keyword.value for keyword in creates[0].keywords}
    assert isinstance(options.get("transactional"), ast.Constant)
    assert options["transactional"].value is True
    assert isinstance(options.get("before_snapshot"), ast.Name)
    assert options["before_snapshot"].id == "protect"
