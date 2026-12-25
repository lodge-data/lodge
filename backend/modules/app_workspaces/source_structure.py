"""Deterministic structure checks for generated app source trees."""

from __future__ import annotations

import re
from typing import Mapping

from backend.modules.app_workspaces.static_analysis_types import Finding

MAX_APP_FILE_LINES = 300
MIN_COMPONENT_SPLIT_CHARS = 1_500
MIN_COMPONENT_SPLIT_TAGS = 12
MAX_COLLAPSED_AVERAGE_LINE_CHARS = 180
MIN_COLLAPSED_SOURCE_CHARS = 1_200

_JSX_OPENING_TAG = re.compile(r"<(?!/|>|Fragment\b)[A-Za-z][\w.:-]*(?:\s|/?>)")
_SOURCE_EXTENSIONS = (".tsx", ".ts", ".jsx", ".js", ".css")
_COMPONENT_EXTENSIONS = (".tsx", ".jsx")


def structure_findings(source_files: Mapping[str, str]) -> list[Finding]:
    """Find source trees that are not maintainable React projects."""

    findings: list[Finding] = []
    if "src/main.tsx" not in source_files:
        findings.append(
            Finding(
                kind="entrypoint_missing",
                path="src/main.tsx",
                message="A React app workspace must retain its src/main.tsx entry point.",
            )
        )

    for path in sorted(source_files):
        if not path.endswith(_SOURCE_EXTENSIONS):
            continue
        content = source_files[path]
        lines = content.splitlines()
        line_count = len(lines)
        if line_count > MAX_APP_FILE_LINES:
            findings.append(
                Finding(
                    kind="source_file_too_large",
                    path=path,
                    message=(
                        f"This hand-written source file is {line_count} lines; the limit is "
                        f"{MAX_APP_FILE_LINES}. Split it into focused modules."
                    ),
                )
            )
        nonblank = [line for line in lines if line.strip()]
        if (
            len(content) >= MIN_COLLAPSED_SOURCE_CHARS
            and nonblank
            and len(content) / len(nonblank) > MAX_COLLAPSED_AVERAGE_LINE_CHARS
        ):
            findings.append(
                Finding(
                    kind="source_collapsed",
                    path=path,
                    message=(
                        "Substantial source is collapsed into too few lines. Format it with "
                        "one statement per line and multiline JSX so it can be reviewed and "
                        "patched safely."
                    ),
                )
            )

    app = source_files.get("src/App.tsx")
    component_files = [
        path
        for path in source_files
        if path.startswith("src/components/") and path.endswith(_COMPONENT_EXTENSIONS)
    ]
    if app and not component_files:
        tag_count = len(_JSX_OPENING_TAG.findall(app))
        if len(app) >= MIN_COMPONENT_SPLIT_CHARS or tag_count >= MIN_COMPONENT_SPLIT_TAGS:
            findings.append(
                Finding(
                    kind="app_not_componentized",
                    path="src/App.tsx",
                    message=(
                        "This nontrivial app has no component modules. Keep src/App.tsx as "
                        "composition and extract meaningful UI sections into "
                        "src/components/*.tsx."
                    ),
                )
            )
    return findings


__all__ = [
    "MAX_APP_FILE_LINES",
    "MAX_COLLAPSED_AVERAGE_LINE_CHARS",
    "MIN_COLLAPSED_SOURCE_CHARS",
    "MIN_COMPONENT_SPLIT_CHARS",
    "MIN_COMPONENT_SPLIT_TAGS",
    "structure_findings",
]
