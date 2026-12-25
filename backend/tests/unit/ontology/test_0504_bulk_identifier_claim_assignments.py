from __future__ import annotations

import importlib
from unittest.mock import MagicMock, call

import pytest

MIGRATION = importlib.import_module(
    "backend.migrations.versions.0504_bulk_identifier_claim_assignments"
)


def test_replacement_index_recovers_an_invalid_named_build(monkeypatch) -> None:
    bind = MagicMock()
    bind.exec_driver_sql.side_effect = [
        MagicMock(scalar_one=lambda: True),
        MagicMock(scalar_one=lambda: True),
    ]
    execute = MagicMock()
    monkeypatch.setattr(MIGRATION.op, "get_bind", lambda: bind)
    monkeypatch.setattr(MIGRATION.op, "execute", execute)

    MIGRATION._create_valid_indexes_concurrently(
        {"ix_replacement": "ON entity_identifier_claims (entity_id)"}
    )

    assert execute.call_args_list == [
        call("DROP INDEX CONCURRENTLY ix_replacement"),
        call(
            "CREATE INDEX CONCURRENTLY IF NOT EXISTS ix_replacement "
            "ON entity_identifier_claims (entity_id)",
        ),
    ]


def test_replacement_index_refuses_to_drop_predecessor_when_build_is_invalid(
    monkeypatch,
) -> None:
    bind = MagicMock()
    bind.exec_driver_sql.side_effect = [
        MagicMock(scalar_one=lambda: False),
        MagicMock(scalar_one=lambda: False),
    ]
    monkeypatch.setattr(MIGRATION.op, "get_bind", lambda: bind)
    monkeypatch.setattr(MIGRATION.op, "execute", MagicMock())

    with pytest.raises(RuntimeError, match="replacement index is invalid"):
        MIGRATION._create_valid_indexes_concurrently(
            {"ix_replacement": "ON entity_identifier_claims (entity_id)"}
        )
