"""Paid SDK construction stays behind the admitted transport boundaries."""

from __future__ import annotations

import ast
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# These modules own the raw transports and gate their public operations.
RAW_TRANSPORT_OWNERS = {
    "core/llm/client.py",
    "core/embeddings/openai.py",
    "core/embeddings/funding.py",
    "core/embeddings/batch_funding.py",
    "core/llm/customer_endpoint_client.py",
}
# Builders in core/llm/customer_endpoint_client.py that return a raw transport.
RAW_TRANSPORT_BUILDERS = {"async_openai", "sync_openai"}
# Only funding adapters may construct a raw transport after committing admission.
UNFUNDED_CALLERS = {
    "core/llm/funded_client.py",
    "core/agent/loop/funded_session.py",
}


def test_new_openai_clients_cannot_bypass_funding_boundaries():
    assert (ROOT / "core/llm/client.py").is_file()
    violations = []
    for area in ("core", "modules", "api", "enterprise", "workers"):
        for path in (ROOT / area).rglob("*.py"):
            relative = path.relative_to(ROOT).as_posix()
            tree = ast.parse(path.read_text())
            constructors = set()
            modules = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.ImportFrom) and node.module == "openai":
                    constructors.update(
                        alias.asname or alias.name
                        for alias in node.names
                        if alias.name in {"OpenAI", "AsyncOpenAI", "Client", "AsyncClient"}
                    )
                if isinstance(node, ast.Import):
                    modules.update(
                        alias.asname or alias.name for alias in node.names if alias.name == "openai"
                    )
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                raw = (
                    (
                        isinstance(node.func, ast.Name)
                        and node.func.id in constructors | RAW_TRANSPORT_BUILDERS
                    )
                    or (
                        isinstance(node.func, ast.Attribute)
                        and isinstance(node.func.value, ast.Name)
                        and node.func.value.id in modules
                        and node.func.attr in {"OpenAI", "AsyncOpenAI", "Client", "AsyncClient"}
                    )
                    or (
                        isinstance(node.func, ast.Attribute)
                        and node.func.attr in RAW_TRANSPORT_BUILDERS
                    )
                )
                if raw and relative not in RAW_TRANSPORT_OWNERS:
                    violations.append(f"{relative}:{node.lineno}: raw provider client")
                name = node.func.id if isinstance(node.func, ast.Name) else ""
                if (
                    name in {"make_async_chat_client", "make_sync_chat_client"}
                    and any(
                        keyword.arg == "funded"
                        and isinstance(keyword.value, ast.Constant)
                        and keyword.value.value is False
                        for keyword in node.keywords
                    )
                    and relative not in UNFUNDED_CALLERS
                ):
                    violations.append(f"{relative}:{node.lineno}: funding bypass")
    assert not violations, "\n".join(violations)
