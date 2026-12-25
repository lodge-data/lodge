"""Find package imports the app compiler cannot resolve because they are undeclared.

The compiler (frontend/src/modules/app-workspace/appCompiler.ts) resolves every
bare import against the workspace's declared dependencies and fails the build
with "Dependency X is not declared" for any package missing from them. Only
Lodge's own modules are served without a declaration. Saying so on the write
lets an agent fix package.json before it ever runs a build.
"""

from __future__ import annotations

import re
from typing import Iterator, Mapping

from backend.modules.app_workspaces.static_analysis_types import SCRIPT_EXTENSIONS, Finding

# Served by the compiler itself, never fetched as packages.
_LODGE_SDK = "@lodge/sdk"
_LODGE_COMPONENT_MODULES = frozenset(
    {"@lodge/layout", "@lodge/maps", "@lodge/network", "@lodge/video"}
)

# A specifier named by an import or export statement at a line start, a
# side-effect import, or a dynamic import(). Prose such as JSX text
# "Data from 'HubSpot'" is not a statement. A statement's bindings may span
# lines; the gap before ``from`` stops at = or parentheses (an import has
# neither, so a declaration ends it) and at the next import or export line, so
# each character is scanned by at most one statement and the write path stays
# linear in the size of the source.
_STATEMENT = re.compile(
    r"""^[ \t]*(?:import|export)\b(?P<type>\s+type\b)?"""
    r"""(?:(?!\n[ \t]*(?:import|export)\b)[^;'"=()]){0,2000}?"""
    r"""\bfrom\s*['"](?P<spec>[^'"\s]{1,214})['"]""",
    re.MULTILINE,
)
_SIDE_EFFECT = re.compile(r"""^[ \t]*import\s*['"](?P<spec>[^'"\s]{1,214})['"]""", re.MULTILINE)
_DYNAMIC = re.compile(r"""\bimport\s*\(\s*['"](?P<spec>[^'"\s]{1,214})['"]\s*\)""")
_PACKAGE_NAME = re.compile(r"^(?:@[a-z0-9][\w.-]*/)?[a-z0-9][\w.-]*$", re.IGNORECASE)
_JSX_EXTENSIONS = (".tsx", ".jsx")
# The compiler emits JSX with the automatic runtime, an import of react/jsx-runtime.
_JSX_RUNTIME_PACKAGE = "react"


def dependency_findings(
    source_files: Mapping[str, str], dependencies: Mapping[str, str]
) -> list[Finding]:
    """One finding per package the source needs that ``dependencies`` lacks."""

    first_use: dict[str, str] = {}
    for path in sorted(source_files):
        if not path.endswith(SCRIPT_EXTENSIONS):
            continue
        for package in _packages_needed(path, source_files[path]):
            first_use.setdefault(package, path)
    return [
        Finding(
            kind="dependency_undeclared",
            path=path,
            message=(
                f"{package!r} is imported but not declared in package.json dependencies, "
                "so the build will fail. Add it to dependencies with an exact version "
                "(no ^ or ~)."
            ),
        )
        for package, path in sorted(first_use.items())
        if not (dependencies.get(package) or "").strip()
    ]


def _packages_needed(path: str, content: str) -> Iterator[str]:
    if path.endswith(_JSX_EXTENSIONS):
        yield _JSX_RUNTIME_PACKAGE
    for package in _imported_packages(content):
        if package is None or package == _LODGE_SDK:
            continue
        if package in _LODGE_COMPONENT_MODULES:
            # Lodge's component modules import React pinned to the app's version.
            yield _JSX_RUNTIME_PACKAGE
            continue
        yield package


def _imported_packages(content: str) -> Iterator[str | None]:
    for match in _STATEMENT.finditer(content):
        # esbuild erases type-only imports and re-exports, so they need no package.
        if not match.group("type"):
            yield _package_name(match.group("spec"))
    for pattern in (_SIDE_EFFECT, _DYNAMIC):
        for match in pattern.finditer(content):
            yield _package_name(match.group("spec"))


def _package_name(specifier: str) -> str | None:
    """The package a bare specifier names, or None for relative, URL or alias paths."""

    if specifier.startswith((".", "/")) or ":" in specifier:
        return None
    parts = specifier.split("/")
    name = "/".join(parts[:2]) if specifier.startswith("@") else parts[0]
    return name if _PACKAGE_NAME.fullmatch(name) else None


__all__ = ["dependency_findings"]
