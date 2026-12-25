"""Every migration's revision id fits ``alembic_version.version_num``.

Alembic stores the applied revision in a ``varchar(32)``. A longer id passes
import and review, then fails the upgrade at the moment it records itself,
after the migration's own work ran.
"""

from __future__ import annotations

import ast
from pathlib import Path

VERSIONS = Path(__file__).resolve().parents[3] / "migrations" / "versions"
VERSION_NUM_LENGTH = 32


def _revision(path: Path) -> str | None:
    for node in ast.parse(path.read_text()).body:
        # Both ``revision = "..."`` and the annotated ``revision: str = "..."``.
        if isinstance(node, ast.Assign):
            targets = node.targets
        elif isinstance(node, ast.AnnAssign):
            targets = [node.target]
        else:
            continue
        named = any(isinstance(target, ast.Name) and target.id == "revision" for target in targets)
        if named and isinstance(node.value, ast.Constant) and isinstance(node.value.value, str):
            return node.value.value
    return None


def test_every_revision_id_fits_the_version_table() -> None:
    revisions = {path.name: _revision(path) for path in sorted(VERSIONS.glob("*.py"))}
    assert revisions, "no migrations found"
    missing = [name for name, revision in revisions.items() if revision is None]
    assert missing == [], f"migrations without a literal revision id: {missing}"
    too_long = {
        name: revision
        for name, revision in revisions.items()
        if revision is not None and len(revision) > VERSION_NUM_LENGTH
    }
    assert too_long == {}, f"revision ids longer than {VERSION_NUM_LENGTH} characters: {too_long}"
