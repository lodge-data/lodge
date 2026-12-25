"""Every Codex transport reads credentials through the operator-only gate."""

import ast
from pathlib import Path


def test_codex_credentials_are_gated_before_reading_the_auth_file():
    path = Path(__file__).resolve().parents[3] / "core/llm/chatgpt_codex.py"
    tree = ast.parse(path.read_text())
    loader = next(
        node
        for node in tree.body
        if isinstance(node, ast.FunctionDef) and node.name == "load_chatgpt_codex_auth"
    )
    first = loader.body[0]
    assert isinstance(first, ast.Expr)
    assert isinstance(first.value, ast.Call)
    assert isinstance(first.value.func, ast.Name)
    assert first.value.func.id == "require_codex_access"
