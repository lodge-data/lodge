"""Shared regex-extraction primitives for cross-stack drift tests.

The frontend-parity tests (asset-kind, citation registry, workspace
hub) all share the same shape: read a TypeScript file as text, strip
comments, regex-extract a type-union or Record-literal, and compare
against a backend source of truth. The primitives below factor out
the parts that don't change between tests — comment stripping, the
block matcher for ``const NAME ... = { ... };`` declarations, the
top-level-key regex for ``Record<X, Y>`` map literals, and the
skip-when-frontend-isn't-mounted guard.

Per-test specialization (different declaration names, different
value shapes, sometimes extracting both keys and values rather than
just keys) stays in the individual test files where it belongs.
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[4]

# When the test runs inside a containerized environment without the
# frontend/ tree bind-mounted, the parity tests can't read the
# TypeScript source files. Skip rather than misreport. The dev
# compose mounts frontend/ read-only specifically for these tests;
# the prod image does not, so the same test that fires in CI and
# local-host runs correctly skips inside a prod container.
SKIP_REASON = "frontend/ not visible in this test environment"

# Backend AssetKind values that don't appear on the frontend.
# Mirrored constant: cross-imported by sibling parity tests so the
# exempt set lives in exactly one place. Each entry MUST carry a
# comment explaining why.
BACKEND_ONLY_KINDS: set[str] = {
    # Realtime-channel only — exists so the WebSocket endpoint can
    # resolve conversation models for cross-workspace filter state.
    # Conversations are not listed in the asset catalog or workspace
    # gallery, so the frontend doesn't need a UI representation.
    "conversation",
    # Backend read-model cache only. The network workspace uses this
    # to serve GPU-ready coordinates and LOD hints; users interact with
    # the network workspace/entity graph, not this row as an asset.
    "network_graph_projection",
    # Network relationships are inspected inside the network workspace;
    # their registry entry is hidden from the project asset gallery.
    "relationship",
    # Virtual project-singleton workspace backed by the project row. The
    # model workspace has its own frontend route and is not a gallery asset.
    "model_studio",
    # Private crawl-lake collection. Operators manage it through
    # backend scripts for now; it is not part of the user-facing asset
    # catalog, citation registry, or bundle export surface.
    "web_corpus",
}


_LINE_COMMENT_RE = re.compile(r"//[^\n]*")
_BLOCK_COMMENT_RE = re.compile(r"/\*.*?\*/", re.DOTALL)


def strip_comments(source: str) -> str:
    """Remove TypeScript ``//`` and ``/* */`` comments from source.

    The extraction regexes below assume map keys and union members
    aren't interleaved with comments. A contributor writing
    ``| "foo" // deprecated`` would otherwise silently truncate the
    captured set. Stripping comments up front means the parity tests
    are robust to per-line annotations the codebase doesn't use
    today but might tomorrow.
    """
    return _LINE_COMMENT_RE.sub("", _BLOCK_COMMENT_RE.sub("", source))


def require_files(*paths: Path) -> None:
    """Skip the calling test when any required frontend file is missing."""
    for path in paths:
        if not path.exists():
            pytest.skip(SKIP_REASON)


def extract_record_block(source: str, decl_name: str) -> str:
    """Return the body of ``const <decl_name>... = { ... };``.

    Matches the outer braces of a top-level Record literal whose
    terminator is anchored on a line-start ``};`` so nested ``};``
    inside value object literals can't truncate the capture early.
    Raises ``AssertionError`` if the declaration isn't found — that
    means the parser regex has rotted relative to the frontend
    source, not that the test has a legitimate empty input.
    """
    cleaned = strip_comments(source)
    match = re.search(
        rf"const {re.escape(decl_name)}[^=]*=\s*{{(?P<body>.*?)^}};",
        cleaned,
        re.DOTALL | re.MULTILINE,
    )
    if match is None:
        raise AssertionError(
            f"Could not locate the {decl_name} declaration. The parser "
            "regex is out of date — the map shape changed and this "
            "drift test no longer enforces its contract. Update the regex."
        )
    return match.group("body")


def extract_record_keys(source: str, decl_name: str) -> set[str]:
    """Extract the top-level keys of a Record literal.

    ``Record<X, Y> = { entity: {...}, document: {...}, ... }`` keys
    are unquoted bare identifiers at two-space indent. Deeper
    identifiers belong to value object literals (status, locatorLabel,
    etc.) and are excluded by anchoring on the ``^  <key>: {`` shape.

    A zero-key result is treated as a parser breakage (someone
    reformatted to four-space indent, e.g.) rather than a legitimate
    empty map — fail loudly so we don't silently pass on truncated
    input.
    """
    body = extract_record_block(source, decl_name)
    keys = {m.group(1) for m in re.finditer(r"^  ([a-z][a-z0-9_]*):\s*{", body, re.MULTILINE)}
    if not keys:
        raise AssertionError(
            f"Found zero keys inside {decl_name} — the captured block "
            "is empty or the indent regex no longer matches. Update "
            "the parser before this test rots into a no-op."
        )
    return keys


def extract_type_union(source: str, type_name: str) -> set[str]:
    """Extract literal members of a TypeScript type union.

    Matches the shape::

        export type <type_name> =
          | "entity"
          | "datatable"
          ...;

    Comments are stripped first, so trailing ``// note`` annotations
    don't truncate the captured set.
    """
    cleaned = strip_comments(source)
    match = re.search(
        rf"export type {re.escape(type_name)}\s*=\s*(?P<body>(?:\s*\|\s*\"[^\"]+\")+)\s*;",
        cleaned,
    )
    if match is None:
        raise AssertionError(
            f"Could not locate the {type_name} type union. The parser "
            "regex is out of date — the union shape changed and this "
            "drift test no longer enforces its contract. Update the regex."
        )
    return set(re.findall(r"\"([^\"]+)\"", match.group("body")))
