from __future__ import annotations

from alembic.config import Config
from alembic.script import ScriptDirectory


def test_alembic_migration_graph_has_exactly_one_head() -> None:
    script = ScriptDirectory.from_config(Config("backend/alembic.ini"))
    heads = script.get_heads()

    assert len(heads) == 1, (
        "Alembic must have exactly one migration head; duplicate revision IDs "
        f"or parallel heads block production deploys. Found: {heads}"
    )
