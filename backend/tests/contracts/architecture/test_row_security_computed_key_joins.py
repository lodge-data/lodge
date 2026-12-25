"""No query joins a table on a ``COALESCE`` key.

Under row security that join can never use the table's primary key and scans
every visible row per outer row (see ``backend.core.db.row_security_joins``).
The rule covers every table, not only the protected ones: the table name is
often interpolated, and the helper costs nothing on an unprotected table.
"""

from __future__ import annotations

import os
import re
from pathlib import Path

import pytest

from backend.core.db.row_security_joins import row_security_from, row_security_join

_BACKEND = Path(__file__).resolve().parents[3]
_SKIPPED_DIRS = {"tests", "migrations", ".venv", "__pycache__", "node_modules"}
_COMPUTED_KEY_JOIN = re.compile(
    r"\b(?:JOIN|FROM)\s+(?P<table>[\w{}.]+)\s+(?:AS\s+)?(?P<alias>[a-z_][a-z0-9_]*)\s+"
    r"(?:ON|WHERE)\s+(?P=alias)\.id\s*=\s*COALESCE\s*\(",
    re.IGNORECASE,
)
# Adjacent string literals (``"... entities entity "`` then ``"WHERE ..."``)
# are one statement; join them so a query split across lines is still seen.
_LITERAL_SEAM = re.compile(r"[\"']\s*\n\s*f?[\"']")


def computed_key_joins(source: str) -> list[str]:
    joined = _LITERAL_SEAM.sub("", source)
    return [match.group(0) for match in _COMPUTED_KEY_JOIN.finditer(joined)]


def _backend_sources():
    for root, dirs, files in os.walk(_BACKEND):
        dirs[:] = [name for name in dirs if name not in _SKIPPED_DIRS]
        for name in files:
            if name.endswith(".py"):
                yield Path(root) / name


def test_backend_sql_never_joins_a_table_on_a_coalesce_key() -> None:
    offenders = {}
    for path in _backend_sources():
        source = path.read_text(encoding="utf-8")
        if "coalesce" not in source.lower():
            continue
        if hits := computed_key_joins(source):
            offenders[str(path.relative_to(_BACKEND))] = hits
    assert offenders == {}, "use row_security_join / row_security_from: " + repr(offenders)


def test_guard_recognizes_the_shapes_that_reached_production() -> None:
    assert computed_key_joins(
        """JOIN entities contributed_entity
              ON contributed_entity.id = COALESCE(
                  candidate_branch_change.resource_id, contribution.entity_id)"""
    )
    assert computed_key_joins("JOIN data_tables datatable ON datatable.id = COALESCE(a, b)")
    assert computed_key_joins('f"JOIN {table} t ON t.id=coalesce(change.resource_id,x) "')
    assert computed_key_joins(
        '''"NOT EXISTS (SELECT 1 FROM entities entity "
                "WHERE entity.id = COALESCE(keeper.logical_id, target.keeper_entity_id)"'''
    )
    assert not computed_key_joins(row_security_join("entities", "winner", "a.x, a.y"))
    assert not computed_key_joins("SELECT 1 FROM " + row_security_from("entities", "e", "a, b"))


@pytest.mark.parametrize(
    ("table", "alias"),
    [
        ("entities; DROP TABLE entities", "winner"),
        ("entities", "winner x"),
        ("public.entities", "e"),
    ],
)
def test_helper_refuses_unsafe_identifiers(table: str, alias: str) -> None:
    with pytest.raises(ValueError):
        row_security_join(table, alias, "a.x")
