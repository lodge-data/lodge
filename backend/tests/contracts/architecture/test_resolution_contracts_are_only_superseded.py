"""A new resolution contract version must come from the shared supersede path.

Approved name rules live on ``EntityResolutionContract.name_rules``. They are
curated judgement -- somebody read the corpus and decided that a canonical name
denotes one entity -- and their loss is silent: the next report just says
``rules=0`` and the adjudicator gets the whole quadratic workload back.

Every destruction found so far had the same shape. Some path needed to change
one part of a contract's policy, so it built the successor row by hand from the
fields it happened to care about, and every field it did not name -- name rules
among them -- was reset to the model default. It happened in the service create,
in the admin PATCH route, in the default-contract bootstrap that runs at the
start of every resolution run, and in the tabular source-defined sync that
re-runs on every materialization. Four independent authors, one mistake.

``supersede_contract`` removes the class of bug: it copies the superseded
version by reflection over the mapper, so a caller states only what it changes
and a column added to the model later cannot be dropped by anybody. The
companion test in ``backend/tests/api/test_resolution_contract_supersede_paths``
proves the existing paths carry every column. This one is what stops a FIFTH
path appearing: a hand-built ``EntityResolutionContract(...)`` anywhere in
shipped code fails here, whatever fields it lists, because the fields it lists
are never the problem.

A source scan rather than a runtime assertion, because the point is to fail on
code that no test exercises yet.
"""

from __future__ import annotations

import ast
import pathlib

import pytest

pytestmark = pytest.mark.contract

#: This file sits at backend/tests/contracts/architecture/, so the fourth
#: parent is the repository root.
_ROOT = pathlib.Path(__file__).resolve().parents[4]

_MODEL = "EntityResolutionContract"

#: The blessed constructor, and the fixture seeders that build whole synthetic
#: projects from nothing. A seeder has no predecessor version to carry forward
#: and no rules to destroy: it runs against a project it just created.
_ALLOWED: dict[str, str] = {
    "backend/modules/ontology/identity_resolution/contract_admin.py": (
        "the shared supersede path itself"
    ),
    "backend/modules/ontology/stress_fixture/resolution_contracts.py": (
        "stress fixture seeding a synthetic project"
    ),
    "backend/modules/ontology/stress_fixture/probabilistic.py": (
        "stress fixture seeding a synthetic project"
    ),
}


def _constructor_sites(source: str) -> list[int]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return []
    lines: list[int] = []
    for node in ast.walk(tree):
        if not isinstance(node, ast.Call):
            continue
        func = node.func
        name = (
            func.id
            if isinstance(func, ast.Name)
            else func.attr
            if isinstance(func, ast.Attribute)
            else None
        )
        if name == _MODEL:
            lines.append(node.lineno)
    return lines


def test_no_shipped_module_builds_a_resolution_contract_by_hand() -> None:
    offenders: list[str] = []
    for path in sorted((_ROOT / "backend").rglob("*.py")):
        rel = path.relative_to(_ROOT).as_posix()
        if rel in _ALLOWED or rel.startswith("backend/tests/"):
            continue
        try:
            source = path.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if _MODEL not in source:
            continue
        offenders.extend(f"{rel}:{line}" for line in _constructor_sites(source))

    assert not offenders, (
        f"These modules construct {_MODEL} directly. A hand-built row resets "
        "every column the author did not think to list, which is how approved "
        "name rules were destroyed four separate times. Author the version "
        "through supersede_contract (backend/modules/ontology/"
        "identity_resolution/contract_admin.py), passing only the policy you "
        "are changing. Offenders: " + "; ".join(offenders)
    )


def test_the_allowlist_names_only_files_that_exist() -> None:
    """A stale allowlist entry is a hole nobody can see."""

    missing = [rel for rel in _ALLOWED if not (_ROOT / rel).exists()]
    assert not missing, f"allowlisted files no longer exist: {missing}"
