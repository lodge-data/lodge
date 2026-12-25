"""Infrastructure crashes must never count as security enforcement evidence."""

import ast
import importlib.util
from pathlib import Path

import pytest

spec = importlib.util.spec_from_file_location(
    "boundary_gate", Path(__file__).resolve().parents[1] / "security/verify-agent-access-boundaries.py"
)
assert spec is not None and spec.loader is not None
gate = importlib.util.module_from_spec(spec)
spec.loader.exec_module(gate)


@pytest.mark.parametrize("case", gate.CASES, ids=lambda case: case[0])
def test_every_release_mutation_matches_a_current_enforcement_call_site(case):
    source = (gate.ROOT / case[1]).read_text()
    changed = gate.mutation(source, case)
    assert changed != source
    ast.parse(changed)


def test_denial_assertion_counts():
    assert gate.behavioral_kill(
        1,
        "selected",
        [
            dict(
                nodeid="selected",
                phase="call",
                error="AssertionError",
                assertion_in_test=True,
            )
        ],
    )


@pytest.mark.parametrize(
    "field,value",
    [
        ("phase", "setup"),
        ("error", "TypeError"),
        ("phase", "teardown"),
        ("nodeid", "other"),
        ("assertion_in_test", False),
    ],
)
def test_wrong_failure_does_not_count(field, value):
    report = dict(nodeid="selected", phase="call", error="AssertionError", assertion_in_test=True)
    report[field] = value
    assert not gate.behavioral_kill(1, "selected", [report])


def test_missing_or_multiple_failures_do_not_count():
    report = dict(nodeid="selected", phase="call", error="AssertionError", assertion_in_test=True)
    assert not gate.behavioral_kill(1, "selected", [])
    assert not gate.behavioral_kill(1, "selected", [report, report])
    assert not gate.behavioral_kill(2, "selected", [report])


def test_turn_memo_bypass_retains_the_actions_identity_scopes():
    case = next(case for case in gate.CASES if case[0] == "turn-memo")
    source = (gate.ROOT / case[1]).read_text()
    mutated = ast.parse(gate.mutation(source, case))
    wrapper = next(node for node in mutated.body if isinstance(node, ast.ClassDef))
    execute = next(
        node
        for node in wrapper.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "execute"
    )
    memo, action = execute.body
    assert isinstance(memo, ast.With) and isinstance(action, ast.With)
    assert any("authz_memo_scope" in ast.unparse(item.context_expr) for item in memo.items)
    assert {ast.unparse(item.context_expr.func) for item in action.items} == {
        "tenant_scope",
        "principal_scope",
        "personal_default_scope",
        "acting_credential_scope",
    }
    original = ast.parse(source)
    original_wrapper = next(
        node
        for node in original.body
        if isinstance(node, ast.ClassDef) and node.name == "AuthorizedTool"
    )
    original_execute = next(
        node
        for node in original_wrapper.body
        if isinstance(node, ast.AsyncFunctionDef) and node.name == "execute"
    )
    # The complete action, including pipeline evidence publication, must survive.
    assert ast.dump(action) == ast.dump(original_execute.body[0].body[-1])
    assert any(
        isinstance(node, ast.Await)
        and isinstance(node.value, ast.Call)
        and ast.unparse(node.value.func) == "self._tool.execute"
        for node in ast.walk(action)
    )
