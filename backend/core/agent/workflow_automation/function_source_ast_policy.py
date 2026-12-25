"""AST-level source validation for authored function code.

The OS sandbox (``backend.core.sandbox.os_launch``) is the boundary for
function code; this check is defense in depth that gives authors a precise
error before a run. It is target-aware: a call is refused because of what its
receiver resolves to (an import alias, a module re-export, a path argument),
never because of its attribute name alone, so ``rows.remove(1)``,
``context.run()``, ``Image.open(BytesIO(data))`` and ``frame.to_csv()`` pass
while ``io.open(path)``, ``frame.to_csv(path)`` and ``len.__self__`` do not.
The tables it consults live in ``function_source_io_catalog``.
"""

from __future__ import annotations

import ast

from backend.core.agent.workflow_automation.function_source_analyzer import (
    SourceViolation,
    analyze_function_source,
)
from backend.core.agent.workflow_automation.function_source_io_catalog import (
    BOUNDARY_IMPORT_ROOTS,
)

__all__ = ["BOUNDARY_IMPORT_ROOTS", "validate_transform_only_function_source"]


def validate_transform_only_function_source(source_code: str, *, index: int) -> None:
    """Reject function source that reaches files, processes, the network, or internals."""

    try:
        tree = ast.parse(source_code)
    except SyntaxError as exc:
        raise ValueError(
            f"functions[{index}].source_code has invalid Python syntax: {exc.msg}"
        ) from exc
    _validate_run_interface(tree, index=index)
    _validate_boundary_imports(tree, index=index)
    violations = analyze_function_source(tree)
    if violations:
        raise ValueError(_violation_message(violations, index=index))


def _violation_message(violations: list[SourceViolation], *, index: int) -> str:
    items = "; ".join(
        f"line {violation.lineno}: `{violation.construct}` {violation.reason}"
        for violation in violations
    )
    alternatives = " ".join(dict.fromkeys(violation.alternative for violation in violations))
    return f"functions[{index}].source_code is not allowed: {items}. {alternatives}"


def _validate_run_interface(tree: ast.Module, *, index: int) -> None:
    run_defs = [
        node for node in tree.body if isinstance(node, ast.FunctionDef) and node.name == "run"
    ]
    if len(run_defs) != 1:
        raise ValueError(
            f"functions[{index}].source_code must define exactly one "
            "`def run(context): ...` entrypoint."
        )
    args = run_defs[0].args
    if (
        len(args.posonlyargs) != 0
        or len(args.args) != 1
        or args.args[0].arg != "context"
        or args.vararg is not None
        or args.kwonlyargs
        or args.kwarg is not None
        or args.defaults
        or args.kw_defaults
    ):
        raise ValueError(
            f"functions[{index}].source_code must define `def run(context): ...` "
            "with no extra parameters."
        )


def _validate_boundary_imports(tree: ast.Module, *, index: int) -> None:
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name.split(".", 1)[0] in BOUNDARY_IMPORT_ROOTS:
                    _raise_boundary_error(index, f"import {alias.name}")
        elif isinstance(node, ast.ImportFrom):
            if (node.module or "").split(".", 1)[0] in BOUNDARY_IMPORT_ROOTS:
                _raise_boundary_error(index, f"from {node.module} import ...")


def _raise_boundary_error(index: int, detail: str) -> None:
    raise ValueError(
        f"functions[{index}].source_code cannot use network, filesystem, process, "
        f"database, or cloud I/O ({detail}); use connector_nodes with existing "
        "first-party connectors for ingestion, writeback_nodes for output delivery, "
        "and keep function source code to transforms over workflow inputs."
    )


def _literal_string(node: ast.AST | None) -> str | None:
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None
