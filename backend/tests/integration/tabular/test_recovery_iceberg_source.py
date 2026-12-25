"""Materialization recovery reads an Iceberg source as completely as a native one.

The bounded snapshot and timeline sources serve both engines. An Iceberg source
is read from its pinned snapshot within the same budgets, and a read that is
over budget, interrupted, or overtaken by a newer version never certifies.

Recovery runs only inside the materialization worker's reviewed system scope,
on the worker's own privileged session, so each case does the same.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from dataclasses import replace
from pathlib import Path

import pandas as pd
import pytest
from sqlalchemy import Engine, text
from sqlmodel import Session

from backend.config import settings
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.tables.ingestion.core import build_schema_snapshot
from backend.core.tables.transactions import commit_append, commit_snapshot
from backend.models.tables.data_tables import STORAGE_FORMAT_ICEBERG, DataTable
from backend.modules.ontology.tabular_mapping.materialization.recovery_source import (
    RecoveryReadLimit,
    iter_bounded_source_batches,
)
from backend.modules.ontology.tabular_mapping.materialization.recovery_timeline_source import (
    iter_timeline_source_batches,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    access_fixture as access_fixture,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    iceberg_catalog as iceberg_catalog,
)
from backend.tests.integration.tabular.test_governed_table_reader import (
    native_storage as native_storage,
)
from backend.tests.integration.tabular.test_table_row_rule_backfill import system
from backend.tests.support.data_access import AccessFixture

pytestmark = pytest.mark.integration

ROWS = pd.DataFrame(
    {
        "account_id": ["A", "B", "C"],
        "amount": [10, 20, 30],
        "active": [True, False, True],
    }
)


@pytest.fixture
def db_session(
    owner_engine: Engine,
    access_fixture: AccessFixture,
    iceberg_catalog: object,
    monkeypatch: pytest.MonkeyPatch,
) -> Iterator[Session]:
    """The worker's privileged session inside its system scope and its run's tenant."""
    monkeypatch.setattr(settings, "iceberg_enabled", True)
    monkeypatch.setattr(settings, "new_table_storage_format", STORAGE_FORMAT_ICEBERG)
    with owner_engine.begin() as connection:
        connection.execute(
            text(
                "INSERT INTO tenants (id, name, slug, display_name, status, settings_json, "
                "created_at, updated_at) VALUES (:id, :slug, :slug, :slug, 'active', "
                "'{}'::jsonb, now(), now()) ON CONFLICT DO NOTHING"
            ),
            {"id": access_fixture.tenant, "slug": f"access-{access_fixture.tenant}"},
        )
    with system(monkeypatch), tenant_scope(access_fixture.tenant), Session(owner_engine) as session:
        yield session


@pytest.fixture
def source(db_session: Session, access_fixture: AccessFixture) -> DataTable:
    table = DataTable(
        tenant_id=access_fixture.tenant,
        project_id=access_fixture.project,
        display_name="accounts",
        pg_table_name=f"data_{access_fixture.project.hex[:8]}_{uuid.uuid4().hex[:8]}",
        columns=build_schema_snapshot(ROWS),
        row_count=0,
        storage_format=STORAGE_FORMAT_ICEBERG,
    )
    db_session.add(table)
    db_session.commit()
    commit_snapshot(
        db_session,
        datatable_id=table.id,
        df=ROWS,
        schema_snapshot=build_schema_snapshot(ROWS),
        idempotency_key="accounts",
    )
    db_session.commit()
    db_session.refresh(table)
    assert table.storage_format == STORAGE_FORMAT_ICEBERG
    return table


def _snapshot(session: Session, table: DataTable, audit: dict, **overrides):
    args = dict(
        table=table,
        transaction_id=table.live_transaction_id,
        columns=["account_id", "amount"],
        check_cancel=lambda: None,
        audit=audit,
        limits=RecoveryReadLimit(),
    )
    args.update(overrides)
    return iter_bounded_source_batches(session, **args)


def _timeline(session: Session, table: DataTable, audit: dict, tmp_path: Path, **overrides):
    args = dict(
        table=table,
        transaction_id=table.live_transaction_id,
        columns=["account_id", "amount", "active"],
        row_predicates={"active": lambda value: value is True},
        check_cancel=lambda: None,
        audit=audit,
        limits=RecoveryReadLimit(),
        local_file=tmp_path / "source.parquet",
        max_local_bytes=64 * 1024 * 1024,
    )
    args.update(overrides)
    return iter_timeline_source_batches(session, **args)


def test_snapshot_read_returns_every_row_of_the_pinned_version(
    db_session: Session, source: DataTable
) -> None:
    audit: dict = {}

    rows = [row for batch in _snapshot(db_session, source, audit) for row in batch.to_pylist()]

    assert sorted((row["account_id"], row["amount"]) for row in rows) == [
        ("A", 10),
        ("B", 20),
        ("C", 30),
    ]
    assert audit["complete"] is True
    assert audit["rows_total"] == audit["decoded_rows"] == 3
    assert sum(entry["rows"] for entry in audit["files"]) == 3


def test_timeline_read_filters_logical_rows_like_native(
    db_session: Session, source: DataTable, tmp_path: Path
) -> None:
    audit: dict = {}

    rows = [
        row for batch in _timeline(db_session, source, audit, tmp_path) for row in batch.to_pylist()
    ]

    assert sorted(row["account_id"] for row in rows) == ["A", "C"]
    assert audit["complete"] is True
    assert (audit["logical_rows"], audit["matching_rows"]) == (3, 2)


@pytest.mark.parametrize(
    "limits",
    [
        replace(RecoveryReadLimit(), decoded_rows=2),
        replace(RecoveryReadLimit(), downloaded_bytes=1),
    ],
    ids=["rows", "bytes"],
)
def test_an_over_budget_source_is_refused_before_it_is_read(
    db_session: Session, source: DataTable, limits: RecoveryReadLimit
) -> None:
    audit: dict = {}

    with pytest.raises(ValueError, match="exceeds its budget"):
        list(_snapshot(db_session, source, audit, limits=limits))

    assert audit.get("complete") is not True


def test_a_missing_column_is_refused(db_session: Session, source: DataTable) -> None:
    with pytest.raises(ValueError, match="missing columns"):
        list(_snapshot(db_session, source, {}, columns=["account_id", "absent"]))


def test_a_cancelled_read_never_certifies(db_session: Session, source: DataTable) -> None:
    audit: dict = {}
    calls = 0

    def cancel_after_planning() -> None:
        nonlocal calls
        calls += 1
        if calls > 1:
            raise RuntimeError("cancelled")

    with pytest.raises(RuntimeError, match="cancelled"):
        list(_snapshot(db_session, source, audit, check_cancel=cancel_after_planning))

    assert audit.get("complete") is not True


def test_a_newer_version_during_the_read_never_certifies(
    db_session: Session, source: DataTable
) -> None:
    audit: dict = {}
    batches = _snapshot(db_session, source, audit)
    next(batches)

    commit_append(
        db_session,
        datatable_id=source.id,
        df=pd.DataFrame({"account_id": ["D"], "amount": [40], "active": [False]}),
        schema_snapshot=source.columns,
        idempotency_key="newer",
    )
    db_session.commit()

    with pytest.raises(ValueError, match="source changed"):
        list(batches)
    assert audit.get("complete") is not True
