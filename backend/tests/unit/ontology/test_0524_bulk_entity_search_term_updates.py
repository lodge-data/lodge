"""Contract checks for set-based entity search-term update maintenance."""

from __future__ import annotations

import importlib

MIGRATION = importlib.import_module(
    "backend.migrations.versions.0524_bulk_entity_search_term_updates"
)


def test_upgrade_replaces_row_trigger_with_transition_table_trigger(monkeypatch) -> None:
    statements: list[str] = []
    monkeypatch.setattr(MIGRATION.op, "execute", statements.append)

    MIGRATION.upgrade()

    sql = "\n".join(statements)
    assert "DROP TRIGGER IF EXISTS trg_entities_refresh_search_terms_update" in sql
    assert "REFERENCING OLD TABLE AS old_entities NEW TABLE AS new_entities" in sql
    assert "FOR EACH STATEMENT" in sql
    assert "DELETE FROM entity_search_terms AS search_term" in sql
    assert "old_entity.id = new_entity.id" in sql
    assert "ON CONFLICT (entity_id, term_kind, search_text) DO UPDATE" in sql
    for column in (
        "canonical_name",
        "aliases",
        "mention_count",
        "archived_at",
        "project_id",
        "tenant_id",
    ):
        assert f"old_entity.{column} IS DISTINCT FROM new_entity.{column}" in sql


def test_downgrade_restores_column_scoped_row_trigger(monkeypatch) -> None:
    statements: list[str] = []
    monkeypatch.setattr(MIGRATION.op, "execute", statements.append)

    MIGRATION.downgrade()

    sql = "\n".join(statements)
    assert "DROP FUNCTION IF EXISTS lodge_refresh_entity_search_terms_bulk_update()" in sql
    assert "AFTER UPDATE OF" in sql
    assert "FOR EACH ROW" in sql
    assert "EXECUTE FUNCTION lodge_refresh_entity_search_terms()" in sql
