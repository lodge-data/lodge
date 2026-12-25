from __future__ import annotations

import importlib
import uuid

import pytest


def test_active_revision_unique_index_migration_creates_partial_unique_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0287_unique_active_entity_graph_revision"
    )
    created_indexes: list[dict] = []
    monkeypatch.setattr(migration.op, "get_bind", lambda: _Connection([]))
    monkeypatch.setattr(
        migration.op,
        "create_index",
        lambda *args, **kwargs: created_indexes.append(
            {"args": args, "kwargs": kwargs}
        ),
    )

    migration.upgrade()

    assert len(created_indexes) == 1
    created = created_indexes[0]
    assert created["args"] == (
        "uq_entity_graph_revision_one_active",
        "entity_graph_revisions",
        ["tenant_id", "project_id"],
    )
    assert created["kwargs"]["unique"] is True
    assert created["kwargs"]["postgresql_nulls_not_distinct"] is True
    assert str(created["kwargs"]["postgresql_where"]) == "status = 'active'"


def test_active_revision_unique_index_migration_refuses_duplicate_active_rows(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0287_unique_active_entity_graph_revision"
    )

    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    monkeypatch.setattr(
        migration.op,
        "get_bind",
        lambda: _Connection(
            [
                {
                    "project_id": project_id,
                    "tenant_id": tenant_id,
                    "active_rows": 2,
                }
            ]
        ),
    )

    with pytest.raises(RuntimeError) as error:
        migration._assert_no_duplicate_active_revisions()

    assert "uq_entity_graph_revision_one_active" in str(error.value)
    assert f"project_id={project_id}" in str(error.value)
    assert f"tenant_id={tenant_id}" in str(error.value)
    assert "active_rows=2" in str(error.value)


class _Connection:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def execute(self, _statement: object) -> "_Result":
        return _Result(self._rows)


class _Result:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def mappings(self) -> "_Result":
        return self

    def all(self) -> list[dict]:
        return self._rows
