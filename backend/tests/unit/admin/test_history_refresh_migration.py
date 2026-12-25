"""History repair can resume after an interrupted concurrent index build."""

import importlib
from contextlib import contextmanager
from unittest.mock import Mock

migration = importlib.import_module("backend.migrations.versions.0871_history_refresh_noop")


def test_repair_precedes_indexes_and_rebuilds_invalid_index(monkeypatch):
    events = []
    connection = Mock()
    connection.scalar.side_effect = [False, True]

    @contextmanager
    def autocommit():
        events.append("commit")
        yield

    op = Mock()
    op.get_bind.return_value = connection
    op.get_context.return_value.autocommit_block = autocommit
    op.create_index.side_effect = lambda *a, **kw: events.append("index")
    monkeypatch.setattr(migration, "op", op)
    monkeypatch.setattr(migration, "_rewrite", lambda **kw: events.append("repair"))
    migration.upgrade()
    assert events == ["repair", "commit", "index", "index"]
    op.drop_index.assert_called_once_with(
        "ix_property_provenance_restricted_entity_id",
        table_name="ontology_property_provenance",
        postgresql_concurrently=True,
    )


def test_repeated_forward_repair_does_not_duplicate_predicates(monkeypatch):
    connection = Mock()
    connection.scalar.side_effect = [migration._WHERE + migration._CHANGED, migration._RESTRICTED]
    op = Mock()
    op.get_bind.return_value = connection
    monkeypatch.setattr(migration, "op", op)
    migration._rewrite(forward=True)
    connection.execute.assert_not_called()
