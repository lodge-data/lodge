"""Only ``stage_state`` reads or writes a branch change's staging columns.

A change's staged state is derived: its explicit flag, or the branch's
stage-all watermark over its change sequence (``stage_state``). Code that
reads ``staged`` off the row, or writes it without drawing a new sequence,
disagrees with every other reader as soon as a branch is staged all at once.
"""

from __future__ import annotations

import re
from pathlib import Path

BACKEND = Path(__file__).resolve().parents[3]
ALLOWED = {
    "modules/project_branches/stage_state.py",
    "models/project_branch_changes.py",
    "models/project_branches.py",
}
EXCLUDED_DIRS = ("tests/", "migrations/versions/")
# Row attributes, ORM columns and raw SQL over the staging columns.
PATTERNS = (
    # ``body.staged`` is the request field of the stage endpoint, not a row.
    re.compile(r"(?<!body)\.(staged|staged_fingerprint|stage_epoch|change_seq|stage_watermark)\b"),
    re.compile(r"\b(staged|stage_epoch)\s+IS\s+(TRUE|FALSE|NULL|NOT|DISTINCT)\b"),
    re.compile(r"\bNOT\s+staged\b|\bWHERE\s+staged\b|\bSET\s+staged\b"),
    re.compile(r"[\"'](staged_fingerprint|stage_epoch|change_seq|stage_watermark)[\"']\s*:"),
)


def _violations() -> list[str]:
    found = []
    for path in sorted(BACKEND.rglob("*.py")):
        relative = path.relative_to(BACKEND).as_posix()
        if relative in ALLOWED or relative.startswith(EXCLUDED_DIRS):
            continue
        for number, line in enumerate(path.read_text().splitlines(), start=1):
            code = line.split("#", 1)[0]
            if any(pattern.search(code) for pattern in PATTERNS):
                found.append(f"{relative}:{number}: {line.strip()}")
    return found


def test_staging_columns_are_read_only_through_stage_state() -> None:
    assert _violations() == []


def test_the_contract_sees_a_direct_read(tmp_path: Path) -> None:
    lines = ["if change.staged:", "WHERE staged IS TRUE", "values(stage_epoch=None)"]
    hits = [line for line in lines if any(p.search(line) for p in PATTERNS)]
    assert hits == lines[:2]
