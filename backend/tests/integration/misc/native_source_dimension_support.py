"""Focused PostgreSQL and DuckDB fixtures for source-dimension tests."""

from __future__ import annotations

import json
import os
import uuid
from collections.abc import Callable, Iterator
from types import SimpleNamespace
from typing import Any

import duckdb
import pyarrow as pa
from sqlalchemy import create_engine, text
from sqlmodel import Session

from backend.modules.ontology.tabular_mapping.materialization import native_source_dimension
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch


def session_fixture() -> Iterator[Session]:
    engine = create_engine(os.environ["TEST_DATABASE_URL"])
    with engine.connect() as connection:
        transaction = connection.begin()
        session = Session(bind=connection, join_transaction_mode="create_savepoint")
        try:
            yield session
        finally:
            session.close()
            transaction.rollback()
    engine.dispose()


def project_fixture() -> SimpleNamespace:
    return SimpleNamespace(id=uuid.uuid4(), tenant_id=uuid.uuid4())


class NativeStore:
    """Real DuckDB without reserving production-sized scratch for tiny tests."""

    def __init__(self, source: RowSource, columns: list[str]) -> None:
        batches = source.iter_arrow_columns(columns)
        assert batches is not None
        first = next(iter(batches))
        self.connection = duckdb.connect()
        self._types = {field.name: field.type for field in first.schema}

    def column_arrow_type(self, column: str) -> Any:
        return self._types[column]

    def execute(self, statement: str) -> Any:
        return self.connection.execute(statement)

    def close(self) -> None:
        self.connection.close()


def source(
    table: pa.Table,
    timings: dict[str, float],
    *,
    probe: Callable[[], None] | None = None,
) -> RowSource:
    rows = table.to_pylist()
    return RowSource(
        count=len(rows),
        columns=table.column_names,
        factory=lambda: iter(rows),
        arrow_columns_factory=lambda columns: iter((table.select(columns),)),
        stage_timings=timings,
        probe=probe,
    )


def scope(
    session: Session,
    project: SimpleNamespace,
) -> tuple[SimpleNamespace, SimpleNamespace, SimpleNamespace, RunScratch]:
    session.execute(
        text("""
            CREATE TEMP TABLE tabular_ontology_materialization_runs (
                id UUID PRIMARY KEY, tenant_id UUID, project_id UUID NOT NULL,
                project_branch_id UUID, datatable_id UUID NOT NULL, mapping_id UUID NOT NULL
            );
            CREATE TEMP TABLE tabular_materialization_run_entities (
                run_id UUID NOT NULL, generation UUID NOT NULL, ordinal BIGINT NOT NULL,
                row_key TEXT NOT NULL, entity_id UUID NOT NULL, contribution_id UUID NOT NULL,
                identity_filter_key TEXT, identity_filter JSONB, is_new BOOLEAN NOT NULL,
                compiled_existing BOOLEAN NOT NULL, changed BOOLEAN NOT NULL,
                property_purged BOOLEAN NOT NULL,
                PRIMARY KEY (run_id, generation, ordinal)
            );
            CREATE INDEX run_entity_row_key
              ON tabular_materialization_run_entities (run_id, generation, row_key);
            CREATE TEMP TABLE entities (
                id UUID PRIMARY KEY, tenant_id UUID, project_id UUID NOT NULL
            );
            CREATE TEMP TABLE entity_tabular_contributions (
                id UUID PRIMARY KEY, tenant_id UUID, project_id UUID NOT NULL,
                project_branch_id UUID, datatable_id UUID NOT NULL, mapping_id UUID NOT NULL,
                identity_values JSONB NOT NULL
            )
        """),
    )
    datatable = SimpleNamespace(id=uuid.uuid4())
    mapping = SimpleNamespace(id=uuid.uuid4(), datatable_id=datatable.id)
    run = SimpleNamespace(id=uuid.uuid4())
    session.execute(
        text("""
            INSERT INTO tabular_ontology_materialization_runs
              (id, tenant_id, project_id, project_branch_id, datatable_id, mapping_id)
            VALUES (:id, :tenant_id, :project_id, NULL, :datatable_id, :mapping_id)
        """),
        {
            "id": run.id,
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "datatable_id": datatable.id,
            "mapping_id": mapping.id,
        },
    )
    scratch = RunScratch(session, run_id=run.id, project_id=project.id, tenant_id=project.tenant_id)
    return datatable, mapping, run, scratch


def entity(
    session: Session, project: SimpleNamespace, name: str, *, tenant_id: Any = ...
) -> SimpleNamespace:
    value = SimpleNamespace(id=uuid.uuid4(), name=name)
    session.execute(
        text("INSERT INTO entities (id, tenant_id, project_id) VALUES (:id, :tenant, :project)"),
        {
            "id": value.id,
            "tenant": project.tenant_id if tenant_id is ... else tenant_id,
            "project": project.id,
        },
    )
    return value


def scratch_row(
    scratch: RunScratch,
    *,
    ordinal: int,
    row_key: str,
    entity_id: uuid.UUID,
    contribution_id: uuid.UUID,
    identity_filter: dict[str, Any] | None,
) -> None:
    scratch.write_entities(
        [
            {
                "ordinal": ordinal,
                "row_key": row_key,
                "entity_id": entity_id,
                "contribution_id": contribution_id,
                "identity_filter_key": None,
                "identity_filter": identity_filter,
                "is_new": True,
                "compiled_existing": False,
                "changed": False,
                "property_purged": False,
            }
        ]
    )


def contribution(
    session: Session,
    project: SimpleNamespace,
    *,
    datatable: SimpleNamespace,
    mapping: SimpleNamespace,
    contribution_id: uuid.UUID,
    identity_values: dict[str, Any],
) -> None:
    session.execute(
        text("""
            INSERT INTO entity_tabular_contributions
              (id, tenant_id, project_id, project_branch_id, datatable_id, mapping_id,
               identity_values)
            VALUES (:id, :tenant_id, :project_id, NULL, :datatable_id, :mapping_id,
                    CAST(:identity_values AS JSONB))
        """),
        {
            "id": contribution_id,
            "tenant_id": project.tenant_id,
            "project_id": project.id,
            "datatable_id": datatable.id,
            "mapping_id": mapping.id,
            "identity_values": json.dumps(identity_values),
        },
    )


def load(
    rows: RowSource,
    *,
    scratch: RunScratch,
    mapping: SimpleNamespace,
    project: SimpleNamespace,
    identity_columns: list[str],
    row_filter_keys: tuple[str, ...] = (),
    deduped: bool = True,
) -> tuple[int, list[tuple[Any, ...]]]:
    store = NativeStore(rows, identity_columns)
    try:
        count = native_source_dimension.create_source_entities(
            store,
            scratch=scratch,
            mapping=mapping,
            identity_columns=identity_columns,
            row_filter_keys=row_filter_keys,
            deduped_entity_source=deduped,
            projection_envelope=SimpleNamespace(
                project_id=project.id,
                tenant_id=project.tenant_id,
                project_branch_id=None,
            ),
            source_rows=rows,
        )
        return count, store.execute("SELECT * FROM lodge_source_entities").fetchall()
    finally:
        store.close()


__all__ = [
    "NativeStore",
    "contribution",
    "entity",
    "load",
    "project_fixture",
    "scope",
    "scratch_row",
    "session_fixture",
    "source",
]
