#!/usr/bin/env python3
"""Classify shipped incomplete-code markers with a small false-positive budget."""

from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SCAN_ROOTS = ("backend", "frontend/src", "training", "scripts", "docs")
TEXT_SUFFIXES = {
    ".md",
    ".py",
    ".ts",
    ".tsx",
    ".js",
    ".mjs",
    ".json",
    ".yml",
    ".yaml",
}
MARKER_RE = re.compile(r"\b(?:TODO|FIXME)\b")
INCOMPLETE_PHRASE_RE = re.compile(
    r"not implemented|NotImplemented|\bpass\s+#|except\b.*\bpass\b|"
    r"coming soon|can be extended later|we can add|future work\b|left as an exercise",
    re.IGNORECASE,
)
ALLOW_RE = re.compile(
    r"NotImplementedError|not_implemented|"
    r"stubbed|stub_|_stub|pytest|"
    r"incomplete-code-audit|agent-loop-schedule|agent-workflows|"
    r"unsupported SCIM endpoints|not implemented in the PR|not implemented yet|"
    r"TODO_MARK|generated-document|leftover-placeholder|"
    r"NotImplementedException|blocked = \(|"
    r"entity_name_quality|run_python/verify_signals|document_workspace/write_actions|"
    r"missing implementation|never return placeholder",
    re.IGNORECASE,
)
SKIP_PARTS = {
    ".git",
    ".venv",
    "node_modules",
    "__pycache__",
    "openapi.json",
}
TEST_PARTS = {"tests", "test"}


def iter_files() -> list[Path]:
    files: list[Path] = []
    for root in SCAN_ROOTS:
        base = ROOT / root
        if not base.exists():
            continue
        if base.is_file():
            files.append(base)
            continue
        for path in base.rglob("*"):
            if not path.is_file() or path.suffix not in TEXT_SUFFIXES:
                continue
            parts = set(path.parts)
            if parts & SKIP_PARTS:
                continue
            files.append(path)
    return files


def is_allowed(path: Path, line: str) -> bool:
    relative = path.relative_to(ROOT)
    parts = set(relative.parts)
    if parts & TEST_PARTS:
        return True
    if ALLOW_RE.search(line):
        return True
    relative_text = relative.as_posix()
    if relative_text == "backend/modules/ontology/timeseries/track.py":
        return "THE SEAM FOR MAP MATCHING (not implemented, deliberately)" in line
    if relative_text == "backend/core/agent/document_workspace/write_actions_native.py":
        return "TBD|TODO|PLACEHOLDER|INSERT|ENTER" in line
    if relative_text == "docs/agent/agent-workflows.md":
        return any(
            phrase in line
            for phrase in (
                "catch shipped TODOs",
                "Search for uppercase `TODO`/`FIXME` markers",
            )
        )
    allowed_paths = (
        "backend/core/connectors/sources/base.py",
        "backend/core/ops/backup/store.py",
        "backend/core/embeddings/base.py",
        "backend/core/agent/sql_exec/execution.py",
        "backend/modules/dmp/**",
        "backend/core/agent/document_workspace/write_actions.py",
        "backend/core/agent/workflow_automation/generation.py",
        "backend/core/agent/workflow_automation/tool_schema.py",
        "backend/core/agent/run_python/verify_signals.py",
        "training/quality/entity_name_quality.py",
        "scripts/incomplete-code-audit.py",
        "docs/agent/agent-loop-schedule.json",
    )
    if any(relative.match(pattern) for pattern in allowed_paths):
        return True
    return False


def contains_finding(line: str) -> bool:
    """Return whether a line carries an incomplete-code signal.

    TODO and FIXME are deliberately case-sensitive. Lowercase and title-case
    forms are ordinary words in localized text (for example Spanish ``todo``),
    while the uppercase forms are the repository's actionable marker syntax.
    Longer incomplete-work phrases remain case-insensitive.
    """
    return bool(MARKER_RE.search(line) or INCOMPLETE_PHRASE_RE.search(line))


def main() -> int:
    findings: list[str] = []
    for path in iter_files():
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError:
            continue
        for line_number, line in enumerate(lines, start=1):
            if not contains_finding(line) or is_allowed(path, line):
                continue
            findings.append(f"{path.relative_to(ROOT)}:{line_number}: {line.strip()}")

    if findings:
        print("Incomplete-code findings:")
        for finding in findings:
            print(f"- {finding}")
        return 1
    print("No shipped incomplete-code markers found.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
