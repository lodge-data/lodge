"""Static extraction of every API call a published app can make.

Three sources, each read from the code that actually runs:

* the SDK modules App Workspace serves to apps (``APP_SDK_SOURCES``): every
  ``transport.get/post/patch/getBinary/upload`` and ``request(...)`` call;
* the App Workspace host bridges' route allowlists (``ALLOWED_ROUTES``,
  ``ALLOWED_BINARY_ROUTES``): every read the in-Lodge app path serves;
* the embedded network pane: every ``apiFetch*`` and ``fetch`` call in the
  import closure of the frame's entry point (``EMBED_ENTRY``), which is the
  code the map and graph run inside a published app.

Each call is normalised to ``(METHOD, "/path/{param}")`` without ``/api``.
"""

from __future__ import annotations

import re
import sys
from collections.abc import Iterable
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
from public_manifest_frontend_calls import (  # noqa: E402
    _call_methods,
    _init_helpers,
    _matching_paren,
    _split_first_argument,
)

REPO = Path(__file__).resolve().parents[4]
FRONTEND_SRC = REPO / "frontend" / "src"
PLACEHOLDER = "{param}"

APP_SDK_SOURCES: tuple[Path, ...] = (
    *sorted((REPO / "sdks" / "typescript" / "src").glob("*.ts")),
    FRONTEND_SRC / "modules" / "app-workspace" / "appSdkModule.ts",
)
APP_BRIDGE_SOURCES: tuple[Path, ...] = (
    FRONTEND_SRC / "modules" / "app-workspace" / "appApiProxyBridge.ts",
    FRONTEND_SRC / "modules" / "app-workspace" / "appApiBinaryBridge.ts",
)
EMBED_ENTRY = FRONTEND_SRC / "app-network-embed-main.tsx"
EMBED_HOST_BRIDGE = FRONTEND_SRC / "modules" / "app-workspace" / "appNetworkFrameBridge.ts"

Call = tuple[str, str]

# ---------------------------------------------------------------------------
# Normalisation
# ---------------------------------------------------------------------------

_BASE_PREFIX = re.compile(r"^\$\{\s*BASE_URL\s*\}")
_IDENTIFIER = re.compile(r"[A-Za-z_$][\w$]*")
_HELPER_CALL = re.compile(r"([A-Za-z_$][\w$]*)\s*\((.*)\)", re.S)


def _top_level_split(text: str, separator: str) -> list[str]:
    """``text`` split at ``separator`` outside brackets and string literals."""

    parts: list[str] = []
    rest = text
    while True:
        index = _top_level_index(rest, separator)
        if index < 0:
            parts.append(rest)
            return parts
        parts.append(rest[:index])
        rest = rest[index + 1 :]


def _top_level_index(text: str, separator: str) -> int:
    depth = 0
    quote: str | None = None
    i = 0
    while i < len(text):
        ch = text[i]
        if quote:
            if ch == "\\":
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
        elif ch == separator and depth == 0:
            return i
        i += 1
    return -1


def _is_literal(expression: str) -> bool:
    return len(expression) >= 2 and expression[0] in "\"'`" and expression[-1] == expression[0]


def _template_text(expression: str, bindings: dict[str, str] | None = None) -> str:
    """The raw text of a literal, ``${name}`` replaced from ``bindings`` or by the placeholder."""

    body = expression[1:-1]
    if expression[0] != "`":
        return body
    out: list[str] = []
    i = 0
    while i < len(body):
        if body.startswith("${", i):
            depth = 1
            j = i + 2
            while j < len(body) and depth:
                depth += {"{": 1, "}": -1}.get(body[j], 0)
                j += 1
            inner = body[i + 2 : j - 1].strip()
            out.append((bindings or {}).get(inner, PLACEHOLDER))
            i = j
        else:
            out.append(body[i])
            i += 1
    return "".join(out)


def _definition(source: str, name: str, before: int) -> str | None:
    """The right-hand side of the last ``const name =`` before ``before``."""

    found = None
    for match in re.finditer(
        r"(?:const|let)\s+" + re.escape(name) + r"\s*(?::[^=]+)?=\s*", source[:before]
    ):
        found = match
    if found is None:
        found = re.search(r"(?:const|let)\s+" + re.escape(name) + r"\s*(?::[^=]+)?=\s*", source)
    if found is None:
        return None
    value = _top_level_split(source[found.end() :], ";")[0]
    return value.split("\n\n", 1)[0].strip()


def _helper(source: str, name: str) -> tuple[list[tuple[str, str | None]], str] | None:
    """Parameters (with literal defaults) and template body of a path helper."""

    match = re.search(
        r"(?:const\s+" + re.escape(name) + r"\s*=\s*\(([^)]*)\)\s*(?::[^=]+)?=>\s*"
        r"|function\s+" + re.escape(name) + r"\s*\(([^)]*)\)[^{]*\{\s*return\s+)(`[^`]*`)",
        source,
    )
    if match is None:
        return None
    params: list[tuple[str, str | None]] = []
    for raw in _top_level_split(match.group(1) or match.group(2) or "", ","):
        raw = raw.strip()
        if not raw:
            continue
        head, _, default = raw.partition("=")
        params.append((head.split(":")[0].strip(), default.strip() or None))
    return params, match.group(3)


def _raw_path(expression: str, source: str, position: int, depth: int = 0) -> str | None:
    """The raw (un-normalised) path text an expression evaluates to."""

    expression = expression.strip()
    if depth > 4 or not expression:
        return None
    parts = _top_level_split(expression, "+")
    if len(parts) > 1:
        return "".join(
            _template_text(part.strip()) if _is_literal(part.strip()) else PLACEHOLDER
            for part in parts
        )
    if _is_literal(expression):
        return _template_text(expression)
    if _IDENTIFIER.fullmatch(expression):
        definition = _definition(source, expression, position)
        return None if definition is None else _raw_path(definition, source, position, depth + 1)
    call = _HELPER_CALL.fullmatch(expression)
    if call is None:
        return None
    helper = _helper(source, call.group(1))
    if helper is None:
        return None
    params, body = helper
    args = [arg.strip() for arg in _top_level_split(call.group(2), ",") if arg.strip()]
    bindings: dict[str, str] = {}
    for index, (name, default) in enumerate(params):
        value = args[index] if index < len(args) else default
        if value is not None and _is_literal(value):
            bindings[name] = _template_text(value)
    return _template_text(body, bindings)


def _api_path(expression: str, source: str, position: int = 0) -> str | None:
    """``/path/{param}`` (no ``/api``) of a path expression, or ``None``."""

    raw = _raw_path(expression, source, position)
    if raw is None:
        return None
    raw = _BASE_PREFIX.sub("", raw)
    if raw.startswith(PLACEHOLDER + "/"):
        # ``${BASE_URL}`` spelled as another expression: still the API base.
        raw = raw[len(PLACEHOLDER) :]
    path = raw.split("?", 1)[0]
    # A placeholder glued to preceding text at the very end is a query suffix.
    path = re.sub(r"(?<=[^/])\{param\}$", "", path)
    path = path.rstrip("/") or path
    if not path.startswith("/"):
        return None
    return path.removeprefix("/api") or None


# ---------------------------------------------------------------------------
# SDK modules
# ---------------------------------------------------------------------------

_TRANSPORT_CALL = re.compile(r"\btransport\.(get|post|patch|getBinary|upload)\s*\(")
_TRANSPORT_METHOD = {"get": "GET", "post": "POST", "patch": "PATCH", "getBinary": "GET"}
_TRANSPORT_METHOD["upload"] = "POST"
_REQUEST_CALL = re.compile(r"\brequest(?:<[^()]*?>)?\s*\(\s*(?:client\.)?ctx\s*,\s*\{")
_OPTION = re.compile(r"""\b(method|path)\s*:\s*""")


def _object_option(text: str, name: str) -> str | None:
    """The source text of option ``name`` in an object literal body."""

    for match in _OPTION.finditer(text):
        if match.group(1) != name:
            continue
        value, _ = _split_first_argument(text[match.end() :])
        return value.strip()
    return None


def sdk_calls(sources: Iterable[Path] = APP_SDK_SOURCES) -> tuple[set[Call], list[str]]:
    calls: set[Call] = set()
    unresolved: list[str] = []
    for file in sources:
        source = file.read_text()
        for match in _TRANSPORT_CALL.finditer(source):
            close = _matching_paren(source, match.end() - 1)
            first, _ = _split_first_argument(source[match.end() : close])
            path = _api_path(first, source, match.start())
            if path is None:
                unresolved.append(f"{file.name}: transport.{match.group(1)}({first.strip()[:60]})")
                continue
            calls.add((_TRANSPORT_METHOD[match.group(1)], path))
        for match in _REQUEST_CALL.finditer(source):
            close = _matching_paren(source, match.end() - 1)
            body = source[match.end() : close]
            method = _object_option(body, "method") or '"GET"'
            path_expression = _object_option(body, "path")
            if path_expression is None:
                unresolved.append(f"{file.name}: request(ctx, {{{body.strip()[:60]}")
                continue
            path = _api_path(path_expression, source, match.start())
            method_name = method.strip("\"'`")
            if path is None or not re.fullmatch(r"[A-Z]+", method_name):
                unresolved.append(f"{file.name}: request(ctx, path: {path_expression[:60]})")
                continue
            calls.add((method_name, path))
    return calls, unresolved


# ---------------------------------------------------------------------------
# Host bridge allowlists
# ---------------------------------------------------------------------------

_ROUTE_ENTRY = re.compile(
    r"\{\s*method:\s*\"(GET|POST|PATCH)\",\s*pattern:\s*"
    r"(?P<pattern>/(?:\\.|[^/\\\n])+/[a-z]*|"
    r"new RegExp\(\s*`[^`]*`(?:,\s*\"[a-z]*\")?,?\s*\)|[A-Z_]+)"
    r"(?P<rest>[^{}]*)\}",
    re.S,
)
_BINARY_ENTRY = re.compile(
    r"(/\^(?:\\.|[^/\\\n])+\$/[a-z]*|new RegExp\(\s*`[^`]*`(?:,\s*\"[a-z]*\")?,?\s*\))"
)
_NAMED_PATTERN = re.compile(
    r"const\s+([A-Z_]+)\s*=\s*(new RegExp\(\s*`[^`]*`(?:,\s*\"[a-z]*\")?,?\s*\))"
)


def _pattern_path(pattern: str) -> str:
    """``/a/{param}/b`` of an anchored route regex from the bridges."""

    if pattern.startswith("new RegExp"):
        body = re.search(r"`([^`]*)`", pattern)
        assert body is not None, pattern
        text = body.group(1)
        # The workspace's project, which a public link names for the app.
        text = text.replace("${CURRENT_PROJECT}", PLACEHOLDER)
        text = re.sub(r"\$\{[^}]+\}", PLACEHOLDER, text)
    else:
        text = pattern[1 : pattern.rindex("/")]
    text = text.removeprefix("^").removesuffix("$")
    text = text.replace("\\/", "/")
    # Alternations and character classes are one dynamic segment each.
    text = re.sub(r"\([^)]*\)", PLACEHOLDER, text)
    text = re.sub(r"\[[^\]]*\](\{[0-9,]+\})?", PLACEHOLDER, text)
    text = re.sub(r"(\{param\})+", PLACEHOLDER, text)
    return text


def bridge_calls(sources: Iterable[Path] = APP_BRIDGE_SOURCES) -> set[Call]:
    """Every route the App Workspace bridges forward, as (method, path)."""

    calls: set[Call] = set()
    for file in sources:
        source = file.read_text()
        named = {name: value for name, value in _NAMED_PATTERN.findall(source)}
        if "ALLOWED_ROUTES" in source:
            block = source[source.index("ALLOWED_ROUTES") :]
            block = block[: block.index("\n];")]
            for match in _ROUTE_ENTRY.finditer(block):
                pattern = named.get(match.group("pattern"), match.group("pattern"))
                calls.add((match.group(1), _pattern_path(pattern)))
        if "ALLOWED_BINARY_ROUTES" in source:
            block = source[source.index("ALLOWED_BINARY_ROUTES") :]
            block = block[: block.index("\n];")]
            for pattern in _BINARY_ENTRY.findall(block):
                calls.add(("GET", _pattern_path(pattern)))
    return calls


# ---------------------------------------------------------------------------
# Embedded network pane
# ---------------------------------------------------------------------------

_IMPORT = re.compile(
    r"""(?:^|\n)\s*(?:import|export)\s+(?:type\s+)?(?:[^"';]*?\sfrom\s+)?["']([^"']+)["']"""
)
_DYNAMIC_IMPORT = re.compile(r"""import\(\s*["']([^"']+)["']\s*\)""")
_FETCH_CALL = re.compile(
    r"\b(apiFetch(?:Stream|ArrayBuffer|CachedArrayBufferResult|Cached)?|fetch)\s*(?:<[^()]*?>)?\s*\("
)
_METHOD_OPTION = re.compile(r"""method\s*:\s*["'`](GET|POST|PUT|PATCH|DELETE)["'`]""")


def _resolve_module(specifier: str, importer: Path) -> Path | None:
    if specifier.startswith("@/"):
        base = FRONTEND_SRC / specifier[2:]
    elif specifier.startswith("."):
        base = (importer.parent / specifier).resolve()
    else:
        return None
    if "?" in specifier:
        return None
    for candidate in (
        base,
        base.with_name(base.name + ".ts"),
        base.with_name(base.name + ".tsx"),
        base / "index.ts",
        base / "index.tsx",
    ):
        if candidate.is_file() and candidate.suffix in {".ts", ".tsx"}:
            return candidate
    return None


def import_closure(entry: Path = EMBED_ENTRY) -> list[Path]:
    """Every first-party module the entry point loads, statically or lazily."""

    seen: set[Path] = set()
    pending = [entry.resolve()]
    while pending:
        file = pending.pop()
        if file in seen:
            continue
        seen.add(file)
        source = file.read_text()
        for specifier in [*_IMPORT.findall(source), *_DYNAMIC_IMPORT.findall(source)]:
            resolved = _resolve_module(specifier, file)
            if resolved is not None and resolved not in seen:
                pending.append(resolved)
    return sorted(seen)


def embed_host_prefixes(bridge: Path = EMBED_HOST_BRIDGE) -> tuple[str, ...]:
    """The path prefixes the workspace host forwards for an embedded network frame.

    The frame loads far more modules than the pane uses (shared chrome reaches
    most of the app), so a call outside these prefixes could never succeed in
    the workspace either; inside them is the frame's working surface.
    """

    source = bridge.read_text()
    block = source[source.index("const ALLOWED_PATHS") :]
    block = block[: block.index("]")]
    return tuple(re.findall(r'"(/[^"]+)"', block))


def _forwarded(path: str, prefixes: tuple[str, ...]) -> bool:
    for prefix in prefixes:
        base = prefix.rstrip("/")
        if path == base or path.startswith(base + "/"):
            return True
    return path in {"/auth/me", "/i18n/locales"} or path.endswith("/files/upload")


def embed_calls(entry: Path = EMBED_ENTRY) -> tuple[set[Call], list[str]]:
    """API calls of the embedded pane's modules that the workspace host forwards."""

    prefixes = embed_host_prefixes()
    calls: set[Call] = set()
    unresolved: list[str] = []
    for file in import_closure(entry):
        relative = file.relative_to(
            FRONTEND_SRC if file.is_relative_to(FRONTEND_SRC) else REPO
        ).as_posix()
        if relative.startswith("api/"):
            # The transport itself, not a call site.
            continue
        source = file.read_text()
        helpers = _init_helpers(source)
        for match in _FETCH_CALL.finditer(source):
            open_index = match.end() - 1
            close = _matching_paren(source, open_index)
            if close < 0:
                continue
            first, rest = _split_first_argument(source[open_index + 1 : close])
            if match.group(1) == "fetch" and "BASE_URL" not in first and "/api/" not in first:
                # A browser fetch of something other than the Lodge API.
                continue
            path = _api_path(first, source, match.start())
            if path is None:
                unresolved.append(f"{relative}: {match.group(1)}({first.strip()[:70]})")
                continue
            if not _forwarded(path, prefixes):
                continue
            # A same-file init helper (``json(body)``) names the method too;
            # treating its call as a GET would hide a write from the parity check.
            methods = {*_METHOD_OPTION.findall(rest), *_call_methods(rest, helpers)}
            for method in sorted(methods) or ["GET"]:
                calls.add((method, path))
    return calls, unresolved


__all__ = [
    "PLACEHOLDER",
    "bridge_calls",
    "embed_calls",
    "import_closure",
    "sdk_calls",
]
