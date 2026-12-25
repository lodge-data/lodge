"""New agent tools require an independently reviewed domain authority entry."""

import ast
from pathlib import Path

import pytest

from backend.core.agent.delegation import _KERNEL_TOOLS
from backend.core.agent.tool_authority import TOOL_DOMAIN_CAPABILITIES

pytestmark = pytest.mark.contract


def test_every_named_agent_tool_has_reviewed_domain_authority():
    agent_root = Path(__file__).resolve().parents[3] / "core" / "agent"
    declared = set()
    for path in agent_root.rglob("*.py"):
        if "evals" in path.parts:
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if not isinstance(node, ast.ClassDef):
                continue
            for method in node.body:
                if not isinstance(method, ast.FunctionDef) or method.name != "name":
                    continue
                for statement in ast.walk(method):
                    if (
                        isinstance(statement, ast.Return)
                        and isinstance(statement.value, ast.Constant)
                        and isinstance(statement.value.value, str)
                    ):
                        declared.add(statement.value.value)
    reviewed = set(TOOL_DOMAIN_CAPABILITIES) | _KERNEL_TOOLS | {"execute_shell"}
    assert declared, "the inventory must actually inspect agent implementations"
    assert declared <= reviewed, f"Unreviewed agent tools: {sorted(declared - reviewed)}"
