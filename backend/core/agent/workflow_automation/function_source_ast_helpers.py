"""Pure AST and string helpers for the function source analyzer."""

from __future__ import annotations

import _string
import ast
import re
import string
from collections.abc import Callable, Iterator

from backend.core.agent.workflow_automation.function_source_bindings import string_fragments
from backend.core.agent.workflow_automation.function_source_io_catalog import (
    REFLECTION_ATTRS,
    CallSpec,
)

_REFLECTION_WORD = re.compile(
    r"\b(" + "|".join(sorted(name for name in REFLECTION_ATTRS if "__" not in name)) + r")\b"
)


def annotation_code_strings(node: ast.AST) -> Iterator[ast.Constant]:
    """String constants in an annotation that are evaluated as type expressions."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        yield node
        return
    if isinstance(node, ast.Subscript):
        head = node.value
        name = head.attr if isinstance(head, ast.Attribute) else getattr(head, "id", None)
        if name == "Literal":
            return
        if name == "Annotated":
            elements = node.slice.elts if isinstance(node.slice, ast.Tuple) else [node.slice]
            yield from annotation_code_strings(elements[0])
            return
    for child in ast.iter_child_nodes(node):
        yield from annotation_code_strings(child)


def find_target(spec: CallSpec, node: ast.Call) -> ast.expr | None:
    if spec.position is not None and len(node.args) > spec.position:
        return node.args[spec.position]
    if any(isinstance(arg, ast.Starred) for arg in node.args):
        return next(arg for arg in node.args if isinstance(arg, ast.Starred))
    for keyword in node.keywords:
        if keyword.arg is None or keyword.arg in spec.keywords:
            return keyword.value
    return None


def keyword_value(node: ast.Call, name: str) -> ast.expr | None:
    return next((keyword.value for keyword in node.keywords if keyword.arg == name), None)


def is_constant(node: ast.expr, value: object) -> bool:
    return (
        isinstance(node, ast.Constant)
        and node.value is value
        or (isinstance(node, ast.Constant) and isinstance(value, str) and node.value == value)
    )


def has_reflection_text(node: ast.expr) -> bool:
    return any("__" in text or _REFLECTION_WORD.search(text) for text in string_fragments(node))


def formatter_findings(
    values: list[ast.expr | None], fold: Callable[[ast.expr], str | None]
) -> list[str]:
    """Reasons to refuse format templates or formatter values (dicts, lambdas, strings)."""
    return [reason for value in values for reason in _formatter_value_findings(value, fold)]


def _formatter_value_findings(
    value: ast.expr | None, fold: Callable[[ast.expr], str | None]
) -> list[str]:
    if value is None or isinstance(value, ast.Lambda):
        return []
    if isinstance(value, ast.Constant) and not isinstance(value.value, str):
        return []
    if isinstance(value, ast.Dict):
        return [reason for item in value.values for reason in _formatter_value_findings(item, fold)]
    template = fold(value)
    if template is None:
        return [
            f"formats `{ast.unparse(value)}`, which is not a constant template; use an "
            "f-string or a constant template"
        ]
    return [
        f"formats the field `{{{field}}}`, which looks up an internal attribute or key"
        for field in template_internal_fields(template)
    ]


def template_internal_fields(template: str) -> list[str]:
    """Replacement fields of a ``str.format`` template that reach an ``_`` name.

    ``'{0.__class__}'`` and ``'{0[__builtins__]}'`` look up attributes and keys
    by name inside ``str.format``, where neither the static attribute rules nor
    the runtime ``getattr`` guard can see them. Nested fields in format specs
    (``'{0:{1.__x__}}'``) are checked too. A malformed template raises at run
    time before formatting anything, so it reports no fields.
    """
    try:
        return list(_internal_fields(template, depth=0))
    except ValueError:
        return []


def _internal_fields(template: str, *, depth: int) -> Iterator[str]:
    if depth > 2:
        return
    for _literal, field_name, format_spec, _conversion in string.Formatter().parse(template):
        if field_name is not None:
            _first, rest = _string.formatter_field_name_split(field_name)
            if any(isinstance(key, str) and key.startswith("_") for _is_attr, key in rest):
                yield field_name
        if format_spec:
            yield from _internal_fields(format_spec, depth=depth + 1)
