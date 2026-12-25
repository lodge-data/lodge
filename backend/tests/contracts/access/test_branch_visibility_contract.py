"""Ratchet: branch ownership is decided by ``branch_visibility`` and nowhere else.

Main owns the rows whose ``project_branch_id`` is NULL today. Merge by
membership (docs/architecture/project-branch-membership-merge.md) widens that to include the
rows of branches merged into Main, which is only safe once every place that
spells the rule by hand calls ``backend.core.ontology.branch_visibility``
instead. A site left behind would either hide merged data from Main or show
branch data on Main.

There are several hundred such sites, so they migrate by subsystem. The baseline
records how many each file still has; this test fails when a count rises or a new
file appears, and when a count falls without the baseline being lowered.
"""

from __future__ import annotations

import functools
import re
from pathlib import Path

import pytest

from backend.core.project_branches.merge_classes import LAYERED_TABLES
from backend.tests.contracts.access.production_sources import (
    REPO_ROOT,
    production_python_files,
)

pytestmark = pytest.mark.contract

BASELINE_PATH = Path(__file__).parent / "branch_visibility_baseline.txt"
HELPER_MODULE = "backend/core/ontology/branch_visibility.py"

# A layered table's namespace column holds ``coalesce(project_branch_id, zero)``;
# a merged member's rows keep the member's value, so Main is not the zero UUID.
NAMESPACE = "(?:{})".format(
    "|".join(
        sorted({spec.namespace_column for spec in LAYERED_TABLES.values() if spec.namespace_column})
    )
)

# Each pattern is one way of deciding branch ownership without the helper.
HAND_WRITTEN_OWNERSHIP = re.compile(
    "|".join(
        (
            # SQL: ``x.project_branch_id IS NULL`` / ``IS NOT NULL``.
            r"project_branch_id\s+IS\s+(?:NOT\s+)?NULL",
            # SQL: label equality across tables.
            r"IS\s+(?:NOT\s+)?DISTINCT\s+FROM\s+[\w.]*project_branch_id",
            r"project_branch_id\s+IS\s+(?:NOT\s+)?DISTINCT\s+FROM",
            r"\w+\.project_branch_id\s*=\s*\w+\.project_branch_id",
            # SQL: a namespace column scoped by hand. Main's values are
            # ``main_namespace_ids_sql()``; a bind (``branch_scope_id(None)``),
            # the zero UUID or a hand-built array leaves member rows out.
            rf"{NAMESPACE}\s*(?:=|IS\s+(?:NOT\s+)?DISTINCT\s+FROM)\s*coalesce\(",
            rf"{NAMESPACE}\s*=\s*:\w+",
            rf"{NAMESPACE}\s*=\s*'0{{8}}-0{{4}}-0{{4}}-0{{4}}-0{{12}}'",
            rf"{NAMESPACE}\s*=\s*ANY\(\s*ARRAY\[",
            # ORM/Python: a namespace compared with the Main value or its builder.
            rf"{NAMESPACE}\)?\s*[!=]=\s*(?:branch_scope_id\(|MAIN_\w*_ID\b)",
            r"[!=]=\s*MAIN_(?:BRANCH_SCOPE|NAMESPACE)_ID\b",
            r"\bMAIN_(?:BRANCH_SCOPE|NAMESPACE)_ID\s*[!=]=",
            r"\bbranch_scope_id\(\s*None\s*\)",
            # ORM: ``col(X.project_branch_id).is_(None)`` and ``== None``.
            r"project_branch_id\)?\s*\.\s*is_(?:not)?\(\s*None\s*\)",
            r"project_branch_id\)?\s*[!=]=\s*None\b",
            # ORM: the column reached through getattr or a Core table.
            r"getattr\(\s*\w+\s*,\s*(?:[\"']project_branch_id[\"']|\w*scope\w*)\s*\)\)?"
            r"\s*\.\s*is_(?:not)?\(\s*None\s*\)",
            r"\.c\[\s*[\"']project_branch_id[\"']\s*\]\s*\.\s*is_(?:not)?\(\s*None\s*\)",
            # SQL built in an f-string: ``{scope} IS NULL``, ``{alias}.{column} IS NULL``.
            r"\{[\w.]*(?:scope|branch)[\w.]*\}\s+IS\s+(?:NOT\s+)?NULL",
            r"\{alias\}\.\{column\}\s+IS\s+(?:NOT\s+)?NULL",
            # Python: ``row.project_branch_id is None``.
            r"\.project_branch_id\s+is\s+(?:not\s+)?None\b",
            r"\.project_branch_id\s+(?:not\s+)?in\s+[{(\[]\s*None\b",
        )
    ),
    re.IGNORECASE,
)


_MENTIONS_OWNERSHIP = re.compile(r"branch_id|scope_id|MAIN_\w*_ID", re.IGNORECASE)


@functools.cache
def _read_baseline() -> dict[str, int]:
    baseline: dict[str, int] = {}
    for number, raw in enumerate(BASELINE_PATH.read_text().splitlines(), start=1):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(" ", 1)
        if len(parts) != 2 or not parts[0].isdigit():
            raise AssertionError(
                f"{BASELINE_PATH.name}:{number}: expected '<count> <path>', got {raw!r}"
            )
        baseline[parts[1]] = int(parts[0])
    return baseline


@functools.cache
def _count_hand_written() -> dict[str, int]:
    counts: dict[str, int] = {}
    for path in production_python_files():
        relative = str(path.relative_to(REPO_ROOT))
        if relative == HELPER_MODULE:
            continue
        source = path.read_text(encoding="utf-8")
        if not _MENTIONS_OWNERSHIP.search(source):
            continue
        found = len(HAND_WRITTEN_OWNERSHIP.findall(source))
        if found:
            counts[relative] = found
    return counts


def test_no_new_hand_written_branch_ownership() -> None:
    baseline = _read_baseline()
    actual = _count_hand_written()

    appeared = sorted(set(actual) - set(baseline))
    assert not appeared, (
        "These files decide branch ownership by hand. Use main_owned_sql, "
        "same_scope_sql, main_owned_clause, owned_by_clause or is_main_owned from "
        f"backend.core.ontology.branch_visibility: {appeared}"
    )
    grew = {
        path: (baseline[path], count) for path, count in actual.items() if count > baseline[path]
    }
    assert not grew, (
        "These files gained hand-written branch ownership checks; use "
        f"backend.core.ontology.branch_visibility instead: {grew}"
    )


def test_baseline_has_no_stale_entries() -> None:
    """Migrated files leave the baseline, so the ratchet keeps protecting them."""

    baseline = _read_baseline()
    actual = _count_hand_written()

    finished = sorted(path for path in baseline if path not in actual)
    assert not finished, f"Remove these migrated files from {BASELINE_PATH.name}: {finished}"
    shrunk = {
        path: (baseline[path], actual[path])
        for path in baseline
        if path in actual and actual[path] < baseline[path]
    }
    assert not shrunk, f"Lower these counts in {BASELINE_PATH.name}: {shrunk}"


@pytest.mark.parametrize(
    "source",
    [
        "WHERE e.project_branch_id IS NULL",
        "a.project_branch_id IS NOT DISTINCT FROM b.project_branch_id",
        "d.project_branch_id = e.project_branch_id",
        "col(Entity.project_branch_id).is_(None)",
        "Entity.project_branch_id == None",
        "if row.project_branch_id is None:",
        "branch_scope_id = coalesce(project_branch_id, '0')",
        "AND bundle.branch_scope_id = :branch_scope_id",
        "WHERE bundle.branch_scope_id = '00000000-0000-0000-0000-000000000000'::uuid",
        "bundle.branch_scope_id = ANY(ARRAY['00000000-0000-0000-0000-000000000000'::uuid, b])",
        "compact.branch_scope_id IS DISTINCT FROM coalesce(source_row.project_branch_id, z)",
        "col(Assertion.branch_scope_id) == branch_scope_id(current_project_branch_id())",
        "col(Assertion.branch_scope_id) == MAIN_NAMESPACE_ID",
        "None if assertion.branch_scope_id == MAIN_BRANCH_SCOPE_ID else scope",
        '"branch_scope_id": branch_scope_id(None),',
        'col(getattr(model, "project_branch_id")).is_(None)',
        "col(getattr(model, scope_attribute)).is_(None)",
        'table.c["project_branch_id"].is_(None)',
        "JOIN entities main ON main.{scope} IS NULL",
        'f" AND {project_branch_id_sql} IS NOT NULL"',
        'f"{alias}.{column} IS NULL"',
        "if row.project_branch_id not in {None, branch_id}:",
    ],
)
def test_pattern_recognises_each_hand_written_form(source: str) -> None:
    assert HAND_WRITTEN_OWNERSHIP.search(source)


@pytest.mark.parametrize(
    "source",
    [
        "bundle.branch_scope_id = ANY({main_namespace_ids_sql()})",
        "compact.branch_scope_id = ANY({owned_namespace_ids_sql(branch, param='b')})",
        "namespace_owned_clause(Assertion.branch_scope_id, current_project_branch_id())",
        "chunk.branch_scope_id = bundle.branch_scope_id",
        '"branch_scope_id": branch_scope_id(project_branch_id),',
    ],
)
def test_pattern_accepts_helper_namespace_forms(source: str) -> None:
    assert not HAND_WRITTEN_OWNERSHIP.search(source)
