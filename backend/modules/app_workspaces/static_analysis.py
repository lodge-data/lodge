"""Static checks over an app workspace's source tree.

These exist because the toolchain is structurally blind to a whole class of
defect. A stylesheet that defines ``.record-row`` while the markup renders
``className="entity-row"`` is valid CSS and valid TypeScript: esbuild compiles
it without a warning, the preview throws no error, and every status the agent
can see reports success. The app is simply unstyled, and only a human looking
at pixels finds out.

Everything here is pure text analysis so it runs on every write, server-side,
without a browser or a Node toolchain. Findings are advisory: dynamic class
names and generated markup are legitimate, so a finding names a suspicion for
the agent to check, and never blocks a save.
"""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass, field
from typing import Iterable, Mapping, Sequence

from backend.modules.app_workspaces.capability_call_findings import capability_call_findings
from backend.modules.app_workspaces.class_usage import class_names_used
from backend.modules.app_workspaces.dependency_findings import dependency_findings
from backend.modules.app_workspaces.embedded_data_guard import (
    embedded_data_findings,
    embedded_data_notice,
)
from backend.modules.app_workspaces.file_rows_guard import file_rows_findings
from backend.modules.app_workspaces.map_findings import map_findings
from backend.modules.app_workspaces.performance_findings import performance_findings
from backend.modules.app_workspaces.screen_text_findings import screen_text_findings
from backend.modules.app_workspaces.source_structure import structure_findings
from backend.modules.app_workspaces.static_analysis_types import SCRIPT_EXTENSIONS, Finding
from backend.modules.app_workspaces.tailwind_vocabulary import is_tailwind_utility, utility_of

_RAW_COLOR = re.compile(
    r"(?<![\w-])(?:#[0-9a-fA-F]{3,8}\b|(?:rgb|rgba|hsl|hsla|hwb|lab|lch|oklab|oklch)\s*\()"
)
_NAMED_COLOR_DECLARATION = re.compile(
    r"\b(?:background(?:-color)?|border(?:-[\w-]+)?-color|color|fill|stroke)\s*:\s*"
    r"(?:black|white|gray|grey|red|orange|yellow|green|blue|purple|pink|brown)\b",
    re.IGNORECASE,
)
_GRADIENT = re.compile(r"\b(?:linear|radial|conic)-gradient\s*\(", re.IGNORECASE)
_CUSTOM_FONT = re.compile(
    r"\bfont-family\s*:(?>\s*)(?!inherit\b|var\(\s*--font-(?:geist-sans|geist-mono)\b)",
    re.IGNORECASE,
)
_LODGE_THEME_OVERRIDE = re.compile(
    r"--(?:background|foreground|card|card-foreground|popover|popover-foreground|"
    r"primary|primary-foreground|secondary|secondary-foreground|muted|muted-foreground|"
    r"accent|accent-foreground|destructive|border|input|ring|sidebar|sidebar-foreground|"
    r"sidebar-primary|sidebar-primary-foreground|sidebar-accent|sidebar-accent-foreground|"
    r"sidebar-border|sidebar-ring)\s*:",
    re.IGNORECASE,
)

# A class selector in CSS. Deliberately ignores what follows, so
# ``.a.b``, ``.a > .b``, and ``.a:hover`` all register both names.
_CSS_CLASS = re.compile(r"\.(-?[_a-zA-Z][\w-]*)")
# Strip comments and at-rule preludes before selector extraction so that
# ``@media (max-width: 850px)`` never registers as a class.
_CSS_COMMENT = re.compile(r"/\*.*?\*/", re.DOTALL)
_CSS_BLOCK = re.compile(r"([^{}]*)\{", re.DOTALL)

_RELATIVE_IMPORT = re.compile(
    # The gap excludes ; and newlines as well as quotes: an import statement
    # never spans one, and an unbounded gap made this quadratic in file size.
    r"""(?:import|export)\s[^'";\n]*from\s*['"](\.[^'"]*)['"]|import\s*['"](\.[^'"]*)['"]""",
)

_STYLE_EXTENSIONS = (".css",)
_RESOLVE_EXTENSIONS = ("", ".tsx", ".ts", ".jsx", ".js", ".css", ".json")

# A source line this long is minified. Real formatted TSX and CSS wrap well
# before here, and an agent that minifies to save output tokens produces lines
# in the thousands. 300 rather than 500: shipped apps carried 200-400 char
# lines (multi-statement TSX, one-line media queries) that read as minified
# to any human patching them, while legitimate formatted lines — even long
# Tailwind class strings — stay under this.
MAX_REASONABLE_LINE_CHARS = 300

# A whole source file collapsed onto one or two lines is minified regardless
# of line length: a real module has imports, a declaration, and a body on
# separate lines. Caught separately because a 208-character single-line
# main.tsx sails under the per-line threshold.
MAX_COLLAPSED_FILE_CHARS = 160
MAX_COLLAPSED_FILE_LINES = 2

# A single finding must never flood the tool result with names.
_MAX_ENUMERATED_NAMES = 12

_FIXED_TAILWIND_COLOR = re.compile(
    r"^(?:bg|text|border|ring|outline|divide|placeholder|caret|accent|fill|stroke|"
    r"from|via|to)-(?:slate|gray|zinc|neutral|stone|red|orange|amber|yellow|lime|green|"
    r"emerald|teal|cyan|sky|blue|indigo|violet|purple|fuchsia|pink|rose)"
    r"(?:-\d{2,3})?(?:/\d{1,3})?$|^(?:bg|text|border|ring|outline|fill|stroke)-"
    r"(?:black|white)(?:/\d{1,3})?$"
)


@dataclass
class _Usage:
    class_names: dict[str, set[str]] = field(default_factory=dict)
    defined: dict[str, set[str]] = field(default_factory=dict)


def analyze_sources(
    source_files: Mapping[str, str], dependencies: Mapping[str, str]
) -> list[Finding]:
    """Return every advisory finding for a complete source tree and its dependencies.

    Hardcoded data and then build-breaking findings come first, so a capped list never
    hides them.
    """

    findings: list[Finding] = []
    findings.extend(embedded_data_findings(source_files))
    findings.extend(structure_findings(source_files))
    findings.extend(file_rows_findings(source_files))
    findings.extend(screen_text_findings(source_files))
    findings.extend(_import_findings(source_files))
    findings.extend(dependency_findings(source_files, dependencies))
    usage = _collect(source_files)
    findings.extend(_class_findings(usage))
    findings.extend(_stylesheet_reachability_findings(source_files))
    findings.extend(_module_reachability_findings(source_files))
    findings.extend(map_findings(source_files))
    findings.extend(performance_findings(source_files))
    findings.extend(capability_call_findings(source_files))
    findings.extend(_theme_findings(source_files, usage))
    findings.extend(_formatting_findings(source_files))
    return findings


def _collect(source_files: Mapping[str, str]) -> _Usage:
    usage = _Usage()
    for path, content in source_files.items():
        if path.endswith(SCRIPT_EXTENSIONS):
            names = class_names_used(content)
            if names:
                usage.class_names[path] = names
        elif path.endswith(_STYLE_EXTENSIONS):
            names = _class_names_defined(content)
            if names:
                usage.defined[path] = names
    return usage


def _name_list(names: list[str]) -> str:
    """Enumerate names, capped so one finding cannot flood the tool result."""

    if len(names) <= _MAX_ENUMERATED_NAMES:
        return ", ".join(names)
    shown = ", ".join(names[:_MAX_ENUMERATED_NAMES])
    return f"{shown}, and {len(names) - _MAX_ENUMERATED_NAMES} more"


def _class_names_defined(content: str) -> set[str]:
    stripped = _CSS_COMMENT.sub(" ", content)
    names: set[str] = set()
    for block in _CSS_BLOCK.finditer(stripped):
        selector = block.group(1)
        # An at-rule prelude is not a selector list.
        selector = selector[selector.rfind("}") + 1 :]
        if selector.lstrip().startswith("@"):
            continue
        names.update(match.group(1) for match in _CSS_CLASS.finditer(selector))
    return names


def _class_findings(usage: _Usage) -> list[Finding]:
    defined: set[str] = set()
    for names in usage.defined.values():
        defined |= names
    used: set[str] = set()
    for names in usage.class_names.values():
        used |= names
    findings: list[Finding] = []
    for path in sorted(usage.class_names):
        missing = sorted(
            name for name in usage.class_names[path] - defined if not is_tailwind_utility(name)
        )
        if missing:
            findings.append(
                Finding(
                    kind="class_not_styled",
                    path=path,
                    message=(
                        f"{len(missing)} class name(s) are applied here but no CSS rule "
                        f"defines them: {_name_list(missing)}. These elements render "
                        "unstyled. Either add the rules or correct the names to match "
                        "the stylesheet."
                    ),
                )
            )
    # Only report orphaned rules when the markup styles anything at all;
    # otherwise a stylesheet written ahead of its markup reads as broken.
    if used:
        for path in sorted(usage.defined):
            orphaned = sorted(usage.defined[path] - used)
            if orphaned:
                findings.append(
                    Finding(
                        kind="css_rule_unused",
                        path=path,
                        message=(
                            f"{len(orphaned)} class rule(s) here match no element in the "
                            f"source: {_name_list(orphaned)}. If the markup was renamed, "
                            "these rules stopped applying."
                        ),
                    )
                )
    return findings


def _theme_findings(source_files: Mapping[str, str], usage: _Usage) -> list[Finding]:
    """Flag a second design system inside an otherwise Lodge-native app."""

    findings: list[Finding] = []
    for path in sorted(source_files):
        content = source_files[path]
        if path.endswith(_STYLE_EXTENSIONS):
            stripped = _CSS_COMMENT.sub(" ", content)
            checks = (
                (
                    "lodge_theme_overridden",
                    _LODGE_THEME_OVERRIDE,
                    "This stylesheet overrides Lodge semantic theme tokens, so active "
                    "light/dark mode and tenant branding no longer control the app.",
                ),
                (
                    "fixed_palette_color",
                    _RAW_COLOR,
                    "This stylesheet uses raw color values instead of Lodge semantic or "
                    "chart/state tokens.",
                ),
                (
                    "fixed_palette_color",
                    _NAMED_COLOR_DECLARATION,
                    "This stylesheet uses named fixed colors instead of Lodge semantic or "
                    "chart/state tokens.",
                ),
                (
                    "custom_gradient",
                    _GRADIENT,
                    "This stylesheet adds a custom gradient instead of the Lodge workbench "
                    "surface treatment.",
                ),
                (
                    "custom_font_family",
                    _CUSTOM_FONT,
                    "This stylesheet replaces Lodge typography instead of inheriting the "
                    "host font tokens.",
                ),
            )
            seen_kinds: set[str] = set()
            for kind, pattern, message in checks:
                if kind not in seen_kinds and pattern.search(stripped):
                    findings.append(Finding(kind=kind, path=path, message=message))
                    seen_kinds.add(kind)
        elif path.endswith(SCRIPT_EXTENSIONS) and _RAW_COLOR.search(content):
            findings.append(
                Finding(
                    kind="fixed_palette_color",
                    path=path,
                    message=(
                        "This component contains a raw color value. Use Lodge semantic "
                        "tokens, or chart/state tokens for data encoding."
                    ),
                )
            )

    for path in sorted(usage.class_names):
        fixed = sorted(
            name
            for name in usage.class_names[path]
            if _FIXED_TAILWIND_COLOR.fullmatch(utility_of(name))
        )
        if fixed:
            findings.append(
                Finding(
                    kind="fixed_tailwind_palette",
                    path=path,
                    message=(
                        "Fixed Tailwind palette utilities bypass Lodge light/dark mode and "
                        f"tenant branding: {_name_list(fixed)}. Replace them with semantic "
                        "utilities such as bg-background, bg-card, text-foreground, "
                        "text-muted-foreground, and border-border."
                    ),
                )
            )
    return findings


def _import_findings(source_files: Mapping[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    for path in sorted(source_files):
        if not path.endswith(SCRIPT_EXTENSIONS):
            continue
        for target in _relative_imports(source_files[path]):
            if _resolve(path, target, source_files) is None:
                findings.append(
                    Finding(
                        kind="import_unresolved",
                        path=path,
                        message=(
                            f"The import {target!r} does not resolve to a file in this "
                            "workspace, so the build will fail."
                        ),
                    )
                )
    return findings


def _stylesheet_reachability_findings(source_files: Mapping[str, str]) -> list[Finding]:
    """A stylesheet nothing imports is never bundled, so none of it applies."""

    stylesheets = {path for path in source_files if path.endswith(_STYLE_EXTENSIONS)}
    if not stylesheets:
        return []
    imported: set[str] = set()
    for path, content in source_files.items():
        if not path.endswith(SCRIPT_EXTENSIONS + _STYLE_EXTENSIONS):
            continue
        for target in _relative_imports(content):
            resolved = _resolve(path, target, source_files)
            if resolved is not None and resolved.endswith(_STYLE_EXTENSIONS):
                imported.add(resolved)
    return [
        Finding(
            kind="stylesheet_not_imported",
            path=path,
            message=(
                "No source file imports this stylesheet, so the bundler never includes "
                "it and none of its rules reach the page. Import it from src/main.tsx "
                "or from the component it styles."
            ),
        )
        for path in sorted(stylesheets - imported)
    ]


_ENTRYPOINT = "src/main.tsx"
_NOT_BUNDLED_SUFFIXES = (".d.ts", ".test.ts", ".test.tsx", ".spec.ts", ".spec.tsx")


def _module_reachability_findings(source_files: Mapping[str, str]) -> list[Finding]:
    """A module the entry point never reaches is left over from an earlier version."""

    if _ENTRYPOINT not in source_files:
        return []
    reached = {_ENTRYPOINT}
    pending = [_ENTRYPOINT]
    while pending:
        path = pending.pop()
        for target in _relative_imports(source_files[path]):
            resolved = _resolve(path, target, source_files)
            if resolved is not None and resolved not in reached:
                reached.add(resolved)
                pending.append(resolved)
    unreached = [
        path
        for path in sorted(source_files)
        if path.endswith(SCRIPT_EXTENSIONS)
        and not path.endswith(_NOT_BUNDLED_SUFFIXES)
        and path not in reached
    ]
    return [
        Finding(
            kind="module_unreachable",
            path=path,
            message=(
                f"Nothing imported from {_ENTRYPOINT} reaches this module, so it is not part "
                "of the app. Delete it if an earlier version left it behind, or import it "
                "where it is meant to render."
            ),
        )
        for path in unreached
    ]


def _formatting_findings(source_files: Mapping[str, str]) -> list[Finding]:
    findings: list[Finding] = []
    for path in sorted(source_files):
        if path.endswith(".json") or path.endswith(".html"):
            continue
        content = source_files[path]
        lines = content.splitlines()
        stripped = content.strip()
        if (
            len(stripped) > MAX_COLLAPSED_FILE_CHARS
            and len([line for line in lines if line.strip()]) <= MAX_COLLAPSED_FILE_LINES
        ):
            findings.append(
                Finding(
                    kind="source_minified",
                    path=path,
                    message=(
                        "This whole file is collapsed onto "
                        f"{len(lines)} line(s). Rewrite it formatted — imports, "
                        "declarations, and statements each on their own line; "
                        "collapsed source cannot be reviewed or patched."
                    ),
                )
            )
            continue
        if len(content) <= MAX_REASONABLE_LINE_CHARS:
            continue
        longest = max((len(line) for line in lines), default=0)
        if longest > MAX_REASONABLE_LINE_CHARS:
            findings.append(
                Finding(
                    kind="source_minified",
                    path=path,
                    message=(
                        f"The longest line here is {longest} characters, so this file is "
                        "minified rather than formatted. Rewrite it with one statement "
                        "per line; minified source cannot be reviewed or patched."
                    ),
                )
            )
    return findings


def _relative_imports(content: str) -> Iterable[str]:
    for match in _RELATIVE_IMPORT.finditer(content):
        target = match.group(1) or match.group(2)
        if target:
            yield target


def _resolve(
    importer: str,
    target: str,
    source_files: Mapping[str, str],
) -> str | None:
    base = posixpath.dirname(importer)
    joined = posixpath.normpath(posixpath.join(base, target))
    if joined.startswith(".."):
        return None
    for extension in _RESOLVE_EXTENSIONS:
        candidate = f"{joined}{extension}"
        if candidate in source_files:
            return candidate
    for extension in _RESOLVE_EXTENSIONS[1:]:
        candidate = f"{joined}/index{extension}"
        if candidate in source_files:
            return candidate
    return None


# Said with every write that returns findings, to Lodge's own app agent and to
# MCP and API clients alike, so both hear the same standard.
FINDINGS_GUIDANCE = (
    "These are advisory unless they say the build will fail. Read each one and fix what is "
    "a real defect before reporting the work complete. Project-structure findings, "
    "unresolved imports and undeclared dependencies must be fixed. Lodge "
    "theme findings mean the app departs from Lodge's default styling: use the Lodge theme "
    "variables and semantic utilities instead, unless the person asked for a different look "
    "after hearing that it will stop following Lodge's light and dark mode. Map findings "
    "mean the app draws its own map: embed Lodge's map, EmbeddedNetworkPane, instead. "
    "Delete unreachable modules an earlier version left behind."
)


def findings_guidance(findings: Sequence[Finding]) -> str | None:
    """How to act on ``findings``; hardcoded data first, because it is never optional."""

    if not findings:
        return None
    notice = embedded_data_notice(findings)
    if notice is None:
        return FINDINGS_GUIDANCE
    return f"{notice} The other findings: {FINDINGS_GUIDANCE}"


__all__ = [
    "FINDINGS_GUIDANCE",
    "Finding",
    "MAX_REASONABLE_LINE_CHARS",
    "analyze_sources",
    "findings_guidance",
]
