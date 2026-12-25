"""Input-name validation helpers for Python transforms."""

from __future__ import annotations

import ast
from collections.abc import Sequence

from backend.core.transforms.execution.sql import TransformExecutionError
from backend.core.transforms.input_resolution import ResolvedTransformInput


def literal_input_key_refs(source_code: str) -> set[str]:
    try:
        tree = ast.parse(source_code)
    except SyntaxError:
        return set()
    refs: set[str] = set()
    for node in ast.walk(tree):
        if not isinstance(node, ast.Subscript):
            continue
        if not isinstance(node.value, ast.Name) or node.value.id != "inputs":
            continue
        if isinstance(node.slice, ast.Constant) and isinstance(node.slice.value, str):
            refs.add(node.slice.value)
    return refs


def validate_literal_input_key_refs(
    source_code: str,
    resolved: Sequence[ResolvedTransformInput],
    *,
    missing_message: str,
    error_cls: type[TransformExecutionError],
) -> None:
    referenced = literal_input_key_refs(source_code)
    if not referenced:
        return
    available = {entry.name for entry in resolved}
    missing = sorted(referenced - available)
    if not missing:
        return
    available_text = ", ".join(sorted(available)) if available else "(none)"
    missing_text = ", ".join(missing)
    raise error_cls(
        (
            f"{missing_message}: {missing_text}. "
            f"Available input names: {available_text}. "
            "Update Transform.inputs or the pipeline node input_bindings "
            "to match the names used in source_code."
        )
    )


__all__ = ["literal_input_key_refs", "validate_literal_input_key_refs"]
