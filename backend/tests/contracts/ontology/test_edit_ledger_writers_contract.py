"""Every writer of ``user_overrides`` or ``action_writeback`` also writes the ledger.

The two profile columns are the read-model copy of the ledger rows (G3). A
writer that sets them without recording the edit leaves a value the rebuild
cannot reproduce. Writers are found in the code (Python assignments and SQL
statements) and in the migrated database (functions that write the columns),
and each must be declared here as one of:

* ledgered: records the edit, and names the ledger writer it calls;
* copy: carries values that already have ledger rows, and says how;
* fold: derives the value from members' ledgers (activation).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session

pytestmark = pytest.mark.integration

_BACKEND = Path(__file__).parents[3]
_COLUMNS = {"user_overrides", "action_writeback"}
_SQL_WRITE = re.compile(
    r"(SET|,)\s*(user_overrides|action_writeback)\s*=|INSERT INTO (public\.)?entity_profiles", re.I
)

#: file (relative to backend/) -> (behaviour, token the file must contain)
PYTHON_WRITERS = {
    "modules/ontology/entity_profiles/service.py": ("ledgered", "record_profile_patch"),
    "modules/ontology/entity_profiles/action_layers.py": ("ledgered", "record_action_write"),
    "modules/ontology/entity_profiles/native_bulk.py": ("copy", "lodge_ledger_user_overrides"),
    "modules/project_branches/merge_layered_profile_layers.py": ("fold", "ledger_layers"),
}

#: database function -> (behaviour, token its body must contain)
SQL_WRITERS = {
    "lodge_patch_current_profile": ("ledgered", "upsert_edit_ledger"),
    "lodge_fold_entity_profile_edits": ("fold", "fold_provenance"),
    "lodge_unfold_entity_profile_edits": ("fold", "fold_provenance"),
}


def _python_writers() -> dict[str, str]:
    found: dict[str, str] = {}
    for path in _BACKEND.rglob("*.py"):
        relative = path.relative_to(_BACKEND).as_posix()
        if relative.startswith(("tests/", "migrations/")) or "/tests/" in relative:
            continue
        source = path.read_text()
        if not _COLUMNS & set(re.findall(r"\w+", source)):
            continue
        writes = False
        for node in ast.walk(ast.parse(source)):
            if isinstance(node, (ast.Assign, ast.AugAssign, ast.AnnAssign)):
                targets = node.targets if isinstance(node, ast.Assign) else [node.target]
                writes |= any(isinstance(t, ast.Attribute) and t.attr in _COLUMNS for t in targets)
            elif isinstance(node, ast.Dict):
                writes |= any(
                    isinstance(k, ast.Constant) and k.value in _COLUMNS for k in node.keys
                )
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                writes |= bool(_SQL_WRITE.search(node.value))
        # The comparator reads both columns into keyword arguments; it never writes them.
        if writes and not relative.startswith("modules/ontology/rebuild_compare/"):
            found[relative] = source
    return found


def test_every_python_writer_is_declared_and_records_the_ledger() -> None:
    writers = _python_writers()
    assert set(writers) == set(PYTHON_WRITERS), (
        "a new writer of user_overrides/action_writeback must record a ledger row "
        "(entity_ledger.store) and be declared here"
    )
    for relative, source in writers.items():
        assert PYTHON_WRITERS[relative][1] in source, relative


def test_every_database_writer_is_declared_and_records_the_ledger(db_session: Session) -> None:
    rows = db_session.execute(
        text(
            """SELECT p.proname, p.prosrc FROM pg_proc p
               JOIN pg_namespace n ON n.oid = p.pronamespace
               WHERE n.nspname IN ('public', 'lodge_private')
                 AND (p.prosrc ~* '(set|,)\\s*(user_overrides|action_writeback)\\s*='
                      OR p.prosrc ~* 'insert into (public\\.)?entity_profiles')"""
        )
    ).all()
    found = {name: body for name, body in rows}
    assert set(found) == set(SQL_WRITERS), sorted(set(found) ^ set(SQL_WRITERS))
    for name, body in found.items():
        assert SQL_WRITERS[name][1] in body, name
