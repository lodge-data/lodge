"""Branch commit trees are read through ``commit_tree`` and nowhere else.

A format 2 commit stores only the entries it changed; its tree is the base
snapshot plus the branch's live delta entries at its seq. A reader that selects
``project_branch_commit_entries`` by ``commit_id`` itself sees only that delta
and would silently check or promote a fraction of the branch. Entries are read
by ``backend/modules/project_branches/commit_tree.py`` and written by
``commit_delta.py``; this test rejects any other access to the entry table.
"""

from __future__ import annotations

import re

import pytest

from backend.tests.contracts.access.production_sources import (
    REPO_ROOT,
    production_python_files,
)

pytestmark = pytest.mark.contract

OWNERS = {
    "backend/modules/project_branches/commit_tree.py",
    "backend/modules/project_branches/commit_delta.py",
}

DIRECT_ACCESS = re.compile(
    "|".join(
        (
            # ORM: any column of the entry model, e.g. ``.commit_id == commit.id``.
            r"ProjectBranchCommitEntry\)?\.(?!__tablename__\b)\w+",
            # ORM: loading the model or writing through it.
            r"(?:select|update|insert|delete)\(\s*ProjectBranchCommitEntry\b",
            # SQL: reading or writing the table by name.
            r"(?:FROM|JOIN|UPDATE|INTO)\s+project_branch_commit_entries\b",
            r"project_branch_commit_entries\s+WHERE\s+commit_id",
        )
    ),
    re.IGNORECASE,
)


def _violations() -> list[str]:
    found = []
    for path in production_python_files():
        relative = str(path.relative_to(REPO_ROOT))
        if relative in OWNERS:
            continue
        source = path.read_text(encoding="utf-8")
        if "ommitEntry" not in source and "commit_entries" not in source:
            continue
        for number, line in enumerate(source.splitlines(), start=1):
            if DIRECT_ACCESS.search(line):
                found.append(f"{relative}:{number}: {line.strip()}")
    return found


def test_commit_entries_are_read_only_through_commit_tree() -> None:
    assert _violations() == [], (
        "Read commit trees with backend.modules.project_branches.commit_tree "
        "(commit_tree, tree_subquery or tree_sql):\n" + "\n".join(_violations())
    )


@pytest.mark.parametrize(
    "line",
    [
        ".where(ProjectBranchCommitEntry.commit_id == commit.id)",
        "select(ProjectBranchCommitEntry).where(x)",
        "col(ProjectBranchCommitEntry.resource_kind),",
        "FROM project_branch_commit_entries AS entry",
        'text("SELECT count(*) FROM project_branch_commit_entries WHERE commit_id=:c")',
        "SELECT 1 FROM project_branch_commit_entries entity_entry",
    ],
)
def test_pattern_rejects_direct_reads(line: str) -> None:
    assert DIRECT_ACCESS.search(line)


@pytest.mark.parametrize(
    "line",
    [
        "ProjectBranchCommitEntry.__tablename__,",
        "entry = aliased(ProjectBranchCommitEntry, tree_subquery(commit))",
        "tree, params = tree_sql(commit)",
    ],
)
def test_pattern_allows_helper_use(line: str) -> None:
    assert not DIRECT_ACCESS.search(line)
