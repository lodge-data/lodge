"""Static frontend request extraction for the public API coverage contract."""

from __future__ import annotations

import re
from collections.abc import Mapping
from pathlib import Path

from public_manifest_reviewed_routes import REVIEWED_INDIRECT_CALLS

_REPO = Path(__file__).resolve().parents[4]
_FRONTEND_SRC = _REPO / "frontend" / "src"
_PLACEHOLDER = "{param}"
_METHOD_OPTION = re.compile(r"""method\s*:\s*["'`](POST|PUT|PATCH|DELETE)["'`]""")
_CALL_START = re.compile(
    r"\b(apiFetch(?:Stream)?|uploadFileInChunks|uploadFile|fetch)\s*(?:<[^()]*?>)?\s*\("
)


def _matching_paren(text: str, open_index: int) -> int:
    """Index of the ``)`` closing the ``(`` at ``open_index``, string/template aware."""
    depth = 0
    i = open_index
    quote = None
    template_depth: list[int] = []
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if quote == "`" and ch == "$" and text[i + 1 : i + 2] == "{":
                template_depth.append(depth)
                depth += 1
                quote = None
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
            if template_depth and depth == template_depth[-1]:
                template_depth.pop()
                quote = "`"
            elif depth == 0:
                return i
        i += 1
    return -1


def _split_first_argument(args: str) -> tuple[str, str]:
    """Split call arguments into (first argument, remainder) at the first top level comma."""
    depth = 0
    quote = None
    i = 0
    tdepth: list[int] = []
    while i < len(args):
        ch = args[i]
        if quote:
            if ch == "\\":
                i += 2
                continue
            if quote == "`" and ch == "$" and args[i + 1 : i + 2] == "{":
                tdepth.append(depth)
                depth += 1
                quote = None
                i += 2
                continue
            if ch == quote:
                quote = None
        elif ch in "\"'`":
            quote = ch
        elif ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
            if tdepth and depth == tdepth[-1]:
                tdepth.pop()
                quote = "`"
        elif ch == "," and depth == 0:
            return args[:i], args[i + 1 :]
        i += 1
    return args, ""


def _literal_path(expression: str) -> str | None:
    """Normalise a string or template literal into ``/a/{param}/b``; ``None`` if not one."""
    expression = expression.strip()
    if len(expression) < 2 or expression[0] not in "\"'`" or expression[-1] != expression[0]:
        return None
    body = expression[1:-1]
    # Replace ${...} (nesting aware) with the placeholder.
    out: list[str] = []
    i = 0
    while i < len(body):
        if body.startswith("${", i):
            depth = 1
            j = i + 2
            while j < len(body) and depth:
                depth += {"{": 1, "}": -1}.get(body[j], 0)
                j += 1
            out.append(_PLACEHOLDER)
            i = j
        else:
            out.append(body[i])
            i += 1
    path = "".join(out).split("?", 1)[0]
    # A placeholder glued to preceding text at the very end is a query suffix.
    path = re.sub(r"(?<=[^/])\{param\}$", "", path)
    return path.rstrip("/") or path


_CONST_TEMPLATE = r"(?:const|let)\s+{name}\s*(?::[^=]+)?=\s*(`[^`]*`|\"[^\"]*\")"
_FUNC_RETURN = (
    r"(?:function\s+{name}|const\s+{name}\s*=)\s*[^{{=]*?(?:=>)?\s*\{{?\s*(?:return\s*)?(`[^`]*`)"
)


def _resolve_identifier(source: str, expression: str) -> str | None:
    """Resolve ``name`` or ``name(...)`` or ``${base}/x`` prefixes defined in the same file."""
    head = re.match(r"\s*([A-Za-z_]\w*)\s*(\(|$)", expression)
    if head is None:
        return None
    name = head.group(1)
    match = re.search(_CONST_TEMPLATE.format(name=re.escape(name)), source)
    if match is None:
        match = re.search(_FUNC_RETURN.format(name=re.escape(name)), source, re.S)
    if match is None:
        return None
    return _literal_path(match.group(1))


def _resolve_leading_placeholder(source: str, expression: str) -> str | None:
    """Template such as `${base}/files/${id}`: resolve ``base`` from the same file."""
    match = re.match(r"\s*`\$\{\s*([A-Za-z_]\w*)(?:\([^)]*\))?\s*\}(.*)`\s*$", expression, re.S)
    if match is None:
        return None
    base = _resolve_identifier(source, match.group(1) + "(") or _resolve_identifier(
        source, match.group(1)
    )
    if base is None:
        return None
    rest = _literal_path("`" + match.group(2) + "`") or ""
    return base + rest


_INIT_HELPER = re.compile(
    r"(?:const|let)\s+([A-Za-z_]\w*)\s*=\s*\([^()]*\)\s*(?::\s*[\w.<>\[\]| ]+)?=>\s*\("
    r"|function\s+([A-Za-z_]\w*)\s*\([^()]*\)\s*(?::\s*[\w.<>\[\]| ]+)?\{\s*return\s*[({]"
)


def _init_helpers(source: str) -> dict[str, list[str]]:
    """Same-file helpers that build a request init, e.g. ``json(body)`` → POST.

    ``const json = (body): RequestInit => ({ method: "POST", ... })`` lets a call
    read ``apiFetch(path, json({...}))`` with no literal ``method`` at the call
    site; without this the call would be silently dropped.
    """
    helpers: dict[str, list[str]] = {}
    for match in _INIT_HELPER.finditer(source):
        close = _matching_paren(source, match.end() - 1)
        if close < 0:
            continue
        methods = _METHOD_OPTION.findall(source[match.end() : close])
        if methods:
            helpers[match.group(1) or match.group(2)] = methods
    return helpers


def _call_methods(arguments: str, helpers: Mapping[str, list[str]]) -> list[str]:
    methods = _METHOD_OPTION.findall(arguments)
    for name, helper_methods in helpers.items():
        # A call or a spread (``...json(body)``), never a member such as ``res.json()``.
        if re.search(rf"(?:(?<=\.\.\.)|(?<![\w$.])){re.escape(name)}\s*\(", arguments):
            methods.extend(helper_methods)
    return methods


def extract_calls_from_source(source: str) -> tuple[set[tuple[str, str]], list[str]]:
    """Return ({(METHOD, "/api/path/{param}")}, unresolved call descriptions)."""
    calls: set[tuple[str, str]] = set()
    unresolved: list[str] = []
    helpers = _init_helpers(source)
    constants = {}
    for match in re.finditer(r"\bconst\s+(\w+)\s*(?::\s*RequestInit)?\s*=\s*\{", source):
        close = _matching_paren(source, match.end() - 1)
        if close >= 0:
            constants[match.group(1)] = _METHOD_OPTION.findall(source[match.end() : close])
    for start in _CALL_START.finditer(source):
        callee = start.group(1)
        open_index = start.end() - 1
        close = _matching_paren(source, open_index)
        if close < 0:
            continue
        first, rest = _split_first_argument(source[open_index + 1 : close])
        methods = _call_methods(rest, helpers)
        init, _ = _split_first_argument(rest)
        methods.extend(constants.get(init.strip(), []))
        if not methods:
            continue
        path = _literal_path(first)
        if path is not None and path.startswith(_PLACEHOLDER):
            path = _resolve_leading_placeholder(source, first) or None
        elif path is None:
            path = _resolve_identifier(source, first)
        if path is None or not path.startswith("/"):
            unresolved.append(f"{callee}({first.strip()[:70]}) {methods}")
            continue
        if callee == "fetch":
            if not path.startswith("/api/"):
                continue
        else:
            path = "/api" + path
        for method in methods:
            calls.add((method, path))
    return calls, unresolved


def extract_frontend_calls(root: Path = _FRONTEND_SRC) -> tuple[set[tuple[str, str]], list[str]]:
    calls: set[tuple[str, str]] = set()
    unresolved: list[str] = []
    for path in sorted([*root.rglob("*.ts"), *root.rglob("*.tsx")]):
        relative = path.relative_to(root).as_posix()
        if ".test." in path.name or ".spec." in path.name or "__tests__" in relative:
            continue
        found, missed = extract_calls_from_source(path.read_text())
        calls |= found
        if missed and relative in REVIEWED_INDIRECT_CALLS:
            calls |= set(REVIEWED_INDIRECT_CALLS[relative])
        else:
            unresolved.extend(f"{relative}: {item}" for item in missed)
    return calls, unresolved
