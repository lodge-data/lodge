from __future__ import annotations

import importlib
import uuid

import pytest


def test_migration_creates_partial_unique_active_root_index(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0365_unique_active_entity_resolution_root"
    )
    created_indexes: list[dict] = []
    monkeypatch.setattr(migration.op, "get_bind", lambda: _Connection([]))
    monkeypatch.setattr(
        migration.op,
        "create_index",
        lambda *args, **kwargs: created_indexes.append({"args": args, "kwargs": kwargs}),
    )

    migration.upgrade()

    assert created_indexes == [
        {
            "args": (
                "uq_entity_resolution_runs_one_active_root_per_contract",
                "entity_resolution_runs",
                ["project_id", "contract_id"],
            ),
            "kwargs": {
                "unique": True,
                "postgresql_where": migration._ACTIVE_ROOT_PREDICATE,
            },
        }
    ]
    predicate = str(created_indexes[0]["kwargs"]["postgresql_where"])
    assert "status IN ('queued', 'running', 'cancelling')" in predicate
    assert "engine <> 'graph_repair'" in predicate
    assert "cycle_run_id" in predicate


def test_migration_refuses_duplicate_active_roots(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    migration = importlib.import_module(
        "backend.migrations.versions.0365_unique_active_entity_resolution_root"
    )
    project_id = uuid.uuid4()
    contract_id = uuid.uuid4()
    run_ids = [str(uuid.uuid4()), str(uuid.uuid4())]
    monkeypatch.setattr(
        migration.op,
        "get_bind",
        lambda: _Connection(
            [
                {
                    "project_id": project_id,
                    "contract_id": contract_id,
                    "active_rows": 2,
                    "active_run_ids": run_ids,
                }
            ]
        ),
    )

    with pytest.raises(RuntimeError) as error:
        migration._assert_no_duplicate_active_roots()

    message = str(error.value)
    assert "uq_entity_resolution_runs_one_active_root_per_contract" in message
    assert f"project_id={project_id}" in message
    assert f"contract_id={contract_id}" in message
    assert str(run_ids) in message


class _Connection:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def execute(self, _statement: object) -> _Result:
        return _Result(self._rows)


class _Result:
    def __init__(self, rows: list[dict]) -> None:
        self._rows = rows

    def mappings(self) -> _Result:
        return self

    def all(self) -> list[dict]:
        return self._rows
