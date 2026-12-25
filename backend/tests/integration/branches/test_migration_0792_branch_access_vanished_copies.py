"""Migration 0792 limits the branch property trigger to record changes, and reverses."""

from __future__ import annotations

import importlib
from collections.abc import Iterator

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.engine import Engine

pytestmark = pytest.mark.integration

MIGRATION = importlib.import_module(
    "backend.migrations.versions.0792_branch_access_vanished_copies"
)
_DEFINITION = sa.text(
    "SELECT pg_get_triggerdef(oid) FROM pg_trigger WHERE tgname = 'zz_lodge_branch_property_access'"
)


@pytest.fixture
def connection(owner_engine: Engine, monkeypatch: pytest.MonkeyPatch) -> Iterator[sa.Connection]:
    # Every test shares the trigger. Restore head however a test ends. The
    # migration runs its step in autocommit, as on a real upgrade.
    with owner_engine.connect().execution_options(isolation_level="AUTOCOMMIT") as connection:
        monkeypatch.setattr(MIGRATION, "op", Operations(MigrationContext.configure(connection)))
        try:
            yield connection
        finally:
            if "UPDATE OF" not in connection.scalar(_DEFINITION):
                MIGRATION.upgrade()


def test_the_trigger_fires_only_on_record_columns_and_downgrade_restores_every_update(
    connection: sa.Connection,
) -> None:
    head = connection.scalar(_DEFINITION)
    assert "AFTER INSERT OR UPDATE OF project_id, resource_kind, resource_id" in head

    MIGRATION.downgrade()
    assert "AFTER INSERT OR UPDATE ON public.project_branch_changes" in connection.scalar(
        _DEFINITION
    )

    MIGRATION.upgrade()
    assert connection.scalar(_DEFINITION) == head
