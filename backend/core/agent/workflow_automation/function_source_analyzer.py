"""Target-aware analysis of authored function source.

Resolves each call's receiver through import aliases, module re-exports and
local bindings, then applies the rules in ``function_source_io_catalog``. A
call is refused for what it reaches (a path argument, a module the function
may not import, interpreter internals), never for its attribute name alone.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, replace

from backend.core.agent.workflow_automation.function_source_ast_helpers import (
    annotation_code_strings,
    find_target,
    formatter_findings,
    has_reflection_text,
    is_constant,
    keyword_value,
)
from backend.core.agent.workflow_automation.function_source_bindings import (
    Bindings,
    collect_bindings,
    fold_string,
)
from backend.core.agent.workflow_automation.function_source_io_catalog import (
    ALLOWED_MODULE_DUNDERS,
    BLOCKED_BUILTINS,
    BLOCKED_MODULE_SEGMENTS,
    BLOCKED_MODULE_SEGMENTS_BY_ROOT,
    DOCUMENT_WRITE_METHODS,
    DOCUMENT_WRITE_ROOTS,
    FORMAT_METHODS,
    METHOD_CALLS,
    MODULE_CALLS,
    REFLECTION_ATTRS,
    REFLECTION_BUILTINS,
    REFLECTION_NAMES,
    SAFE_YAML_LOADERS,
    STREAM_CONSTRUCTORS,
    STREAM_WRAPPERS,
    CallSpec,
    Rule,
)

IO_ALTERNATIVE = (
    "Functions transform their inputs in memory: read file inputs from the run "
    "context (content_base64, or open_input(staged_path) for staged files), read "
    "and write io.BytesIO/io.StringIO buffers, and return outputs in the manifest "
    "(or emit_output). Use connector_nodes with existing first-party connectors "
    "for ingestion and writeback_nodes for output delivery."
)
REFLECTION_ALTERNATIVE = (
    "Use ordinary attribute access with literal names on your own values; "
    "interpreter internals and module namespaces are not available to functions."
)
CODE_ALTERNATIVE = (
    "Write the logic as ordinary Python in the function; a run has no terminal, "
    "debugger, or code-from-string evaluation."
)
MODULE_VALUE_ALTERNATIVE = (
    "Call module functions directly where you use them, e.g. json.dumps(value), "
    "so each call can be checked."
)


@dataclass(frozen=True, order=True)
class SourceViolation:
    lineno: int
    construct: str
    reason: str
    alternative: str


def analyze_function_source(tree: ast.Module) -> list[SourceViolation]:
    """Every construct in ``tree`` the function policy refuses, in line order."""
    return _SourceAnalyzer(tree).analyze()


class _SourceAnalyzer:
    def __init__(self, tree: ast.Module) -> None:
        self.tree = tree
        self.bindings: Bindings = collect_bindings(tree)
        self.parents: dict[ast.AST, ast.AST] = {}
        self.violations: set[SourceViolation] = set()

    def analyze(self) -> list[SourceViolation]:
        self._visit(self.tree)
        return sorted(self.violations)

    def _visit(self, root: ast.AST) -> None:
        for parent in ast.walk(root):
            for child in ast.iter_child_nodes(parent):
                self.parents[child] = parent
        for node in ast.walk(root):
            if isinstance(node, ast.ImportFrom) and any(a.name == "*" for a in node.names):
                self._flag(
                    node,
                    f"from {node.module} import *",
                    "imports names that cannot be checked",
                    "Import the names you use explicitly.",
                )
            elif isinstance(node, ast.Name):
                self._check_name(node)
            elif isinstance(node, ast.Attribute):
                self._check_attribute(node)
            elif isinstance(node, ast.Call):
                self._check_call(node)
            elif isinstance(node, (ast.arg, ast.AnnAssign)) and node.annotation is not None:
                self._check_string_annotation(node.annotation)
            elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.returns:
                self._check_string_annotation(node.returns)

    # -- reporting ---------------------------------------------------------

    def _flag(self, node: ast.AST, construct: str, reason: str, alternative: str) -> None:
        lineno = getattr(node, "lineno", 0)
        self.violations.add(SourceViolation(lineno, construct, reason, alternative))

    def _flag_io(self, node: ast.AST, construct: str, reason: str) -> None:
        self._flag(node, construct, reason, IO_ALTERNATIVE)

    def _flag_reflection(self, node: ast.AST, construct: str, reason: str) -> None:
        self._flag(node, construct, reason, REFLECTION_ALTERNATIVE)

    # -- names and attributes ---------------------------------------------

    def _is_builtin(self, name: str) -> bool:
        return name not in self.bindings.aliases and not self.bindings.is_user_bound(name)

    def _is_call_func(self, node: ast.AST) -> bool:
        parent = self.parents.get(node)
        return isinstance(parent, ast.Call) and parent.func is node

    def _is_attribute_base(self, node: ast.AST) -> bool:
        parent = self.parents.get(node)
        return isinstance(parent, ast.Attribute) and parent.value is node

    def _check_name(self, node: ast.Name) -> None:
        if node.id in REFLECTION_NAMES:
            self._flag_reflection(node, node.id, "reaches the interpreter's import machinery")
            return
        if not isinstance(node.ctx, ast.Load):
            return
        if self._is_builtin(node.id):
            if node.id in BLOCKED_BUILTINS:
                self._flag(node, node.id, BLOCKED_BUILTINS[node.id], _builtin_alternative(node.id))
            elif node.id in REFLECTION_BUILTINS and not self._is_call_func(node):
                self._flag_reflection(
                    node,
                    node.id,
                    "is passed as a value; call it directly with a literal attribute name",
                )
            return
        path = self.bindings.aliases.get(node.id)
        if path is None:
            return
        self._check_segments(path, node)
        if self._is_attribute_base(node) or self._is_call_func(node):
            return
        if node.id in self.bindings.module_aliases:
            self._flag(node, node.id, "uses a module object as a value", MODULE_VALUE_ALTERNATIVE)
        else:
            self._check_reference(path, node)

    def _check_attribute(self, node: ast.Attribute) -> None:
        if node.attr in REFLECTION_ATTRS:
            self._flag_reflection(node, ast.unparse(node), "reaches interpreter internals")
        if self._is_attribute_base(node):
            return
        path = self._resolve_path(node)
        if path is not None:
            self._check_segments(path, node)
            if isinstance(node.ctx, ast.Load) and not self._is_call_func(node):
                self._check_reference(path, node)
            return
        if isinstance(node.ctx, ast.Load) and not self._is_call_func(node):
            if node.attr in FORMAT_METHODS:
                self._flag_format_findings(node, ast.unparse(node), [node.value])
                return
            spec = self._method_spec(node)
            if spec is not None and spec.rule is not Rule.STRING_EXPR:
                self._flag_io(
                    node,
                    ast.unparse(node),
                    "is used without being called; call it directly so its target can be checked",
                )

    def _check_reference(self, path: tuple[str, ...], node: ast.AST) -> None:
        if (path[0], path[-1]) in MODULE_CALLS:
            self._flag_io(
                node,
                ast.unparse(node),
                "is used without being called; call it directly so its arguments can be checked",
            )

    def _check_segments(self, path: tuple[str, ...], node: ast.AST) -> None:
        root = path[0]
        root_blocked = BLOCKED_MODULE_SEGMENTS_BY_ROOT.get(root, frozenset())
        for segment in path[1:]:
            if segment.startswith("__") and segment.endswith("__"):
                if segment not in ALLOWED_MODULE_DUNDERS:
                    self._flag_reflection(
                        node, ast.unparse(node), f"reads the module internal `{segment}`"
                    )
            elif segment.startswith("_"):
                self._flag_reflection(
                    node, ast.unparse(node), f"reads the private module member `{segment}`"
                )
            elif segment in BLOCKED_MODULE_SEGMENTS or segment in root_blocked:
                self._flag_io(
                    node, ast.unparse(node), f"reaches `{segment}`, which functions cannot use"
                )

    def _resolve_path(self, node: ast.expr) -> tuple[str, ...] | None:
        if isinstance(node, ast.Name):
            return self.bindings.aliases.get(node.id)
        if isinstance(node, ast.Attribute):
            base = self._resolve_path(node.value)
            return (*base, node.attr) if base is not None else None
        return None

    # -- calls -------------------------------------------------------------

    def _check_call(self, node: ast.Call) -> None:
        for keyword in node.keywords:
            if keyword.arg == "allow_pickle" and not is_constant(keyword.value, False):
                self._flag_io(
                    node, ast.unparse(node), "unpickles data, which can run arbitrary code"
                )
        func = node.func
        if isinstance(func, ast.Name) and self._is_builtin(func.id):
            if func.id in REFLECTION_BUILTINS:
                self._check_reflection_call(node, func.id)
            return
        path = self._resolve_path(func)
        if path is not None:
            spec = MODULE_CALLS.get((path[0], path[-1]))
            if spec is not None:
                self._apply_spec(spec, node)
            elif len(path) > 2 and path[-1] in METHOD_CALLS:
                # ``pd.DataFrame.to_csv(frame, path)``: the unbound method takes
                # its receiver first, so the target sits one position later.
                method_spec = METHOD_CALLS[path[-1]]
                if method_spec.position is not None:
                    method_spec = replace(method_spec, position=method_spec.position + 1)
                self._apply_spec(method_spec, node)
            return
        if isinstance(func, ast.Attribute):
            if func.attr in FORMAT_METHODS:
                self._check_format_call(node, func)
                return
            spec = self._method_spec(func)
            if spec is not None:
                self._apply_spec(spec, node)

    def _check_format_call(self, node: ast.Call, func: ast.Attribute) -> None:
        """``str.format`` looks up the attributes and keys its template names."""
        roots = self._value_roots(func.value, depth=0)
        unbound_str = isinstance(func.value, ast.Name) and func.value.id == "str"
        values: list[ast.expr | None] = [func.value]
        if fold_string(func.value, self.bindings) is None:
            if (unbound_str and self._is_builtin("str")) or "string" in roots:
                # ``str.format(template, ...)``, ``string.Formatter().vformat(template, ...)``
                values = [node.args[0] if node.args else None]
            elif "pandas" in roots:
                # ``Styler.format(formatter)``: formatter strings are format templates.
                values = [*node.args, *(item.value for item in node.keywords)]
        self._flag_format_findings(node, ast.unparse(func), values)

    def _flag_format_findings(
        self, node: ast.AST, construct: str, values: list[ast.expr | None]
    ) -> None:
        for reason in formatter_findings(values, lambda value: fold_string(value, self.bindings)):
            self._flag_reflection(node, construct, reason)

    def _method_spec(self, node: ast.Attribute) -> CallSpec | None:
        spec = METHOD_CALLS.get(node.attr)
        if spec is None and node.attr in DOCUMENT_WRITE_METHODS:
            if self._value_roots(node.value, depth=0) & DOCUMENT_WRITE_ROOTS:
                spec = DOCUMENT_WRITE_METHODS[node.attr]
        return spec

    def _apply_spec(self, spec: CallSpec, node: ast.Call) -> None:
        callee = ast.unparse(node.func)
        if spec.rule is Rule.ALWAYS:
            self._flag_io(node, callee, spec.reason)
        elif spec.rule is Rule.TARGET:
            target = find_target(spec, node)
            if target is not None and not self._is_safe_target(target, spec.accepts_lines, 0):
                self._flag_io(
                    node,
                    callee,
                    f"is given `{ast.unparse(target)}`, which may be a "
                    f"file path or URL, and {spec.reason}",
                )
        elif spec.rule is Rule.YAML_LOADER:
            self._check_yaml_loader(spec, node, callee)
        elif spec.rule is Rule.ATTR_LOOKUP:
            names = node.args if callee.endswith("attrgetter") else node.args[:1]
            for name_node in names:
                self._check_lookup_name(node, callee, name_node, dotted=True)
        elif spec.rule is Rule.FORWARD_REF:
            self._check_code_string(node, callee, node.args[0] if node.args else None)
        elif spec.rule is Rule.PARSER_OPTIONS:
            self._check_parser_options(spec, node, callee)
        elif spec.rule is Rule.STRING_EXPR:
            expression = node.args[0] if node.args else keyword_value(node, "expr")
            if expression is not None and has_reflection_text(expression):
                self._flag_reflection(
                    node, callee, f"{spec.reason} that reaches interpreter internals"
                )

    def _check_yaml_loader(self, spec: CallSpec, node: ast.Call, callee: str) -> None:
        loader = keyword_value(node, "Loader") or (node.args[1] if len(node.args) > 1 else None)
        loader_path = self._resolve_path(loader) if loader is not None else None
        if loader_path is None or loader_path[-1] not in SAFE_YAML_LOADERS:
            self._flag_io(
                node, callee, f"without Loader=yaml.SafeLoader {spec.reason}; use yaml.safe_load"
            )

    def _check_parser_options(self, spec: CallSpec, node: ast.Call, callee: str) -> None:
        unsafe = {
            "no_network": lambda value: not is_constant(value, True),
            "resolve_entities": lambda value: (
                not (is_constant(value, False) or is_constant(value, "internal"))
            ),
            "load_dtd": lambda value: not is_constant(value, False),
            "dtd_validation": lambda value: not is_constant(value, False),
        }
        for keyword in node.keywords:
            check = unsafe.get(keyword.arg or "")
            if check is not None and check(keyword.value):
                self._flag_io(
                    node,
                    callee,
                    f"sets {keyword.arg}, which {spec.reason} from files or the network",
                )

    def _check_reflection_call(self, node: ast.Call, name: str) -> None:
        callee = ast.unparse(node)
        if name == "vars":
            if not node.args:
                self._flag_reflection(node, callee, "exposes the interpreter namespace")
            elif self._resolve_path(node.args[0]) is not None:
                self._flag_reflection(node, callee, "exposes a module namespace")
            return
        if len(node.args) < 2:
            return
        target, name_node = node.args[0], node.args[1]
        target_path = self._resolve_path(target)
        attr = fold_string(name_node, self.bindings)
        if name in {"setattr", "delattr"}:
            self._check_lookup_name(node, callee, name_node, dotted=False)
            return
        if attr is None:
            if target_path is not None:
                self._flag_reflection(
                    node, callee, "looks up a module attribute by a computed name"
                )
            return
        self._check_lookup_name(node, callee, name_node, dotted=False)
        if target_path is not None:
            self._check_segments((*target_path, attr), node)
            self._check_reference((*target_path, attr), node)
        elif name == "getattr" and attr in FORMAT_METHODS:
            self._flag_reflection(
                node,
                callee,
                f"looks up `.{attr}` dynamically; call it directly on a constant template",
            )
        elif name == "getattr" and (attr in METHOD_CALLS or attr in DOCUMENT_WRITE_METHODS):
            self._flag_io(
                node,
                callee,
                f"looks up `.{attr}` dynamically; call it directly so its target can be checked",
            )

    def _check_lookup_name(
        self, node: ast.Call, callee: str, name_node: ast.expr, *, dotted: bool
    ) -> None:
        name = fold_string(name_node, self.bindings)
        if name is None:
            self._flag_reflection(
                node, callee, "takes an attribute name that is not a literal string"
            )
            return
        for part in name.split(".") if dotted else [name]:
            if part in REFLECTION_ATTRS or part.startswith("_"):
                self._flag_reflection(node, callee, f"reaches the internal attribute `{part}`")

    # -- code hidden in strings -------------------------------------------

    def _check_string_annotation(self, annotation: ast.expr) -> None:
        # pydantic and typing.get_type_hints evaluate string annotations as code.
        for child in annotation_code_strings(annotation):
            self._check_code_string(child, ast.unparse(child), child)

    def _check_code_string(self, node: ast.AST, construct: str, value: ast.expr | None) -> None:
        source = fold_string(value, self.bindings)
        if source is None:
            self._flag_reflection(
                node, construct, "evaluates a type expression that is not a literal string"
            )
            return
        try:
            parsed = ast.parse(source.strip(), mode="eval")
        except SyntaxError:
            return
        for child in ast.walk(parsed):
            if hasattr(child, "lineno"):
                child.lineno = getattr(node, "lineno", 0)
        self._visit(parsed)

    # -- targets -----------------------------------------------------------

    def _is_safe_target(self, node: ast.expr, accepts_lines: bool, depth: int) -> bool:
        """True when ``node`` is ``None``, an in-memory buffer, or (for text readers) lines."""
        if depth > 16:
            return False
        if is_constant(node, None):
            return True
        if isinstance(node, ast.Name) and node.id not in self.bindings.aliases:
            values = self.bindings.single_values(node.id)
            return bool(values) and all(
                self._is_safe_target(value, False, depth + 1) for value in values or []
            )
        if isinstance(node, ast.Call) and self._is_stream_call(node, depth):
            return True
        if accepts_lines:
            if isinstance(node, (ast.List, ast.Tuple, ast.ListComp, ast.GeneratorExp)):
                return True
            func = node.func if isinstance(node, ast.Call) else None
            return isinstance(func, ast.Attribute) and func.attr == "splitlines"
        return False

    def _is_stream_call(self, node: ast.Call, depth: int) -> bool:
        func = node.func
        if isinstance(func, ast.Name) and func.id == "open_input" and self._is_builtin(func.id):
            return True
        path = self._resolve_path(func)
        if path is None:
            return False
        key = (path[0], path[-1])
        if key in STREAM_CONSTRUCTORS:
            return True
        if key in STREAM_WRAPPERS:
            inner = (
                node.args[0]
                if node.args
                else keyword_value(node, "buffer") or keyword_value(node, "raw")
            )
            return inner is not None and self._is_safe_target(inner, False, depth + 1)
        spec = MODULE_CALLS.get(key)
        if spec is None or not spec.yields_stream:
            return False
        target = find_target(spec, node)
        if target is None:
            return keyword_value(node, "fileobj") is not None
        return self._is_safe_target(target, False, depth + 1)

    def _value_roots(self, node: ast.expr, *, depth: int) -> set[str]:
        """Import roots an expression's value may come from, e.g. ``lxml`` for a parsed tree."""
        while isinstance(node, (ast.Attribute, ast.Call, ast.Subscript)):
            node = node.func if isinstance(node, ast.Call) else node.value
        if not isinstance(node, ast.Name) or depth > 16:
            return set()
        path = self.bindings.aliases.get(node.id)
        if path is not None:
            return {path[0]}
        roots: set[str] = set()
        for value in self.bindings.values.get(node.id, []):
            if value is not None:
                roots |= self._value_roots(value, depth=depth + 1)
        return roots


def _builtin_alternative(name: str) -> str:
    if name == "open":
        return IO_ALTERNATIVE
    if name in {"globals", "locals"}:
        return REFLECTION_ALTERNATIVE
    return CODE_ALTERNATIVE
