"""Impact preview counts source rows and never creates vocabulary or rewrites files."""

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.modules.permissions.data_access.governance_rules import Progress
from backend.modules.permissions.data_access.table_row_access import preview_table_row_rule
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    save_rule,
    system,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import (
    world as world,
)

pytestmark = pytest.mark.integration


def test_preview_counts_raw_rows_without_mutating_rule_sources(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        stored = save_rule(session, w, key="unseen-preview-key", name="Raw preview")
        before = session.execute(
            text("SELECT live_transaction_id,archived_parquet_key FROM data_tables WHERE id=:id"),
            {"id": w.table_id},
        ).one()
        count = session.scalar(
            text("SELECT count(*) FROM access_keys WHERE project_id=:p"), {"p": w.f.project}
        )
        reports = []
        result = preview_table_row_rule(
            session,
            w.f.project,
            stored.rule,
            stored.id,
            Progress(lambda n: reports.append(n) or True, session.commit, lambda: True),
            actor_id=uuid.UUID(w.f.principal.principal_id),
        )
        assert result == {
            "kind": "classification",
            "target": "table_rows",
            "scanned": 10,
            "matching": 10,
            "added": 10,
            "removed": 0,
            "changed": 0,
            "unseen_values": 1,
        }
        assert reports == [10]
        assert (
            session.scalar(
                text("SELECT count(*) FROM access_keys WHERE project_id=:p"), {"p": w.f.project}
            )
            == count
        )
        assert (
            session.execute(
                text(
                    "SELECT live_transaction_id,archived_parquet_key FROM data_tables WHERE id=:id"
                ),
                {"id": w.table_id},
            ).one()
            == before
        )
        assert not session.scalar(
            text(
                "SELECT EXISTS(SELECT 1 FROM lodge_private.table_row_signing_keys "
                "WHERE project_id=:p)"
            ),
            {"p": w.f.project},
        )


def test_preview_requires_actual_reviewer_and_checks_cancellation(world, monkeypatch):
    w = world
    with system(monkeypatch), Session(w.owner_engine) as session:
        stored = save_rule(session, w, key="first", name="Preview cancellation")
        progress = Progress(lambda n: False, session.commit, lambda: True)
        with pytest.raises(PermissionError, match="persisted initiating"):
            preview_table_row_rule(
                session, w.f.project, stored.rule, stored.id, progress, actor_id=None
            )
        result = preview_table_row_rule(
            session,
            w.f.project,
            stored.rule,
            stored.id,
            progress,
            actor_id=uuid.UUID(w.f.principal.principal_id),
        )
        assert result["cancelled"] and result["scanned"] == 10
