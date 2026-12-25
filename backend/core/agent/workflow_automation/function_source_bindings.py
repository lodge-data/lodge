"""Name bindings the function source policy resolves receivers and targets with.

Collects, for one parsed function source:

* import aliases: local name -> qualified path (``pd`` -> ``("pandas",)``,
  ``o`` -> ``("io", "open")`` for ``from io import open as o``);
* every name the author binds, with the value each binding assigns (``None``
  when the binding is opaque: a parameter, loop target, unpacking, ...);
* string constants a name folds to, so ``getattr(x, name)`` is checked when
  ``name`` is a literal assigned earlier.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field


@dataclass
class Bindings:
    aliases: dict[str, tuple[str, ...]] = field(default_factory=dict)
    module_aliases: set[str] = field(default_factory=set)
    values: dict[str, list[ast.expr | None]] = field(default_factory=dict)

    def is_user_bound(self, name: str) -> bool:
        return name in self.values

    def bind(self, name: str, value: ast.expr | None) -> None:
        self.values.setdefault(name, []).append(value)

    def single_values(self, name: str) -> list[ast.expr] | None:
        """Every value bound to ``name``, or None when any binding is opaque."""
        bound = self.values.get(name)
        if not bound or any(value is None for value in bound):
            return None
        return [value for value in bound if value is not None]


def collect_bindings(tree: ast.AST) -> Bindings:
    bindings = Bindings()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.asname:
                    bindings.aliases[alias.asname] = tuple(alias.name.split("."))
                    bindings.module_aliases.add(alias.asname)
                else:
                    root = alias.name.split(".", 1)[0]
                    bindings.aliases[root] = (root,)
                    bindings.module_aliases.add(root)
        elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
            module_path = tuple(node.module.split("."))
            for alias in node.names:
                if alias.name != "*":
                    bindings.aliases[alias.asname or alias.name] = (*module_path, alias.name)
        else:
            _collect_binding(node, bindings)
    return bindings


def _collect_binding(node: ast.AST, bindings: Bindings) -> None:
    if isinstance(node, ast.Assign):
        for target in node.targets:
            _bind_target(target, node.value, bindings)
    elif isinstance(node, ast.AnnAssign) and node.value is not None:
        _bind_target(node.target, node.value, bindings)
    elif isinstance(node, ast.NamedExpr):
        _bind_target(node.target, node.value, bindings)
    elif isinstance(node, (ast.With, ast.AsyncWith)):
        for item in node.items:
            if item.optional_vars is not None:
                _bind_target(item.optional_vars, item.context_expr, bindings)
    elif isinstance(node, (ast.AugAssign, ast.For, ast.AsyncFor, ast.comprehension)):
        _bind_target(node.target, None, bindings)
    elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
        bindings.bind(node.name, None)
    elif isinstance(node, ast.arg):
        bindings.bind(node.arg, None)
    elif isinstance(node, ast.ExceptHandler) and node.name:
        bindings.bind(node.name, None)
    elif isinstance(node, (ast.MatchAs, ast.MatchStar)) and node.name:
        bindings.bind(node.name, None)
    elif isinstance(node, ast.MatchMapping) and node.rest:
        bindings.bind(node.rest, None)


def _bind_target(target: ast.expr, value: ast.expr | None, bindings: Bindings) -> None:
    if isinstance(target, ast.Name):
        bindings.bind(target.id, value)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for element in target.elts:
            _bind_target(element, None, bindings)
    elif isinstance(target, ast.Starred):
        _bind_target(target.value, None, bindings)


def fold_string(node: ast.expr | None, bindings: Bindings, *, depth: int = 0) -> str | None:
    """The string ``node`` always evaluates to, when that is statically known."""
    if node is None or depth > 16:
        return None
    if isinstance(node, ast.Constant):
        return node.value if isinstance(node.value, str) else None
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left = fold_string(node.left, bindings, depth=depth + 1)
        right = fold_string(node.right, bindings, depth=depth + 1)
        return left + right if left is not None and right is not None else None
    if isinstance(node, ast.JoinedStr):
        parts = [_fold_fstring_part(part, bindings, depth) for part in node.values]
        folded_parts = [part for part in parts if part is not None]
        return "".join(folded_parts) if len(folded_parts) == len(parts) else None
    if isinstance(node, ast.Name):
        values = bindings.single_values(node.id)
        if values is None or node.id in bindings.aliases:
            return None
        folded = {fold_string(value, bindings, depth=depth + 1) for value in values}
        return folded.pop() if len(folded) == 1 else None
    return None


def _fold_fstring_part(part: ast.expr, bindings: Bindings, depth: int) -> str | None:
    if isinstance(part, ast.FormattedValue):
        if part.conversion != -1 or part.format_spec is not None:
            return None
        return fold_string(part.value, bindings, depth=depth + 1)
    return fold_string(part, bindings, depth=depth + 1)


def string_fragments(node: ast.expr) -> list[str]:
    """Literal text inside a string expression, including f-string constant parts."""
    return [
        child.value
        for child in ast.walk(node)
        if isinstance(child, ast.Constant) and isinstance(child.value, str)
    ]
