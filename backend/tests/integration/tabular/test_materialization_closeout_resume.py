"""Late interruption preserves the full prefix and unpublished terminal event."""

from contextlib import contextmanager
from datetime import datetime

import pyarrow as pa
import pytest
from sqlmodel import col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
from backend.models.base import utcnow
from backend.models.events.domain_events import DomainEvent
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    EntityTimeSeriesCache,
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.materialization import batching, native_store, rows
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.modules.ontology.timeseries import cache_normalized
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _seed_ontology,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = pytest.mark.integration


class InterruptedCloseout(BaseException):
    pass


@pytest.mark.parametrize("interrupt_cache", [True, False])
def test_late_interruption_reuses_all_rows_and_keeps_completion_atomic(
    db_session, project, monkeypatch, interrupt_cache
):
    # Three observations exercise real reductions with a small test scratch budget.
    monkeypatch.setattr(native_store, "_FREE_SPACE_RESERVE_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_MIN_SCRATCH_BYTES", 32 * 1024 * 1024)
    monkeypatch.setattr(native_store, "_MAX_SCRATCH_BYTES", 64 * 1024 * 1024)
    _seed_ontology(
        db_session, tenant_id=project.tenant_id, project_id=project.id, entity_types=["person"]
    )
    source = [
        {"id": "one", "name": "First", "region": "North", "at": "2025-01-01", "score": "3"},
        {"id": "two", "name": "Second", "region": "South", "at": "2025-01-01", "score": "7"},
        {"id": "one", "name": "First", "region": "North", "at": "2025-01-02", "score": "5"},
    ]
    table = _datatable(
        db_session,
        project,
        name="Closeout resume",
        columns=_columns("id", "name", "region", "at", "score"),
        pk_columns=["id"],
        row_count=len(source),
    )
    transaction = DataTableTransaction(
        datatable_id=table.id,
        tenant_id=project.tenant_id,
        transaction_type="snapshot",
        parquet_object_key="test/closeout-source.parquet",
        committed_at=utcnow(),
        idempotency_key="closeout-source",
    )
    db_session.add(transaction)
    db_session.flush()
    table.live_transaction_id = transaction.id
    db_session.add(table)
    mapping = _mapping(
        db_session,
        table,
        entity_type="person",
        identity_columns=["id"],
        name_column="name",
        property_mappings=[{"property": "region", "column": "region", "type": "string"}],
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "aggregation": "time_series",
        "time_series_properties": [
            {
                "property": "score",
                "timestamp_column": "at",
                "value_column": "score",
                "value_type": "number",
                "shadow": "latest",
            }
        ],
    }
    db_session.add(mapping)
    db_session.commit()
    mapping_id = mapping.id
    monkeypatch.setattr(
        tabular_mapping, "open_row_stream", fake_arrow_open_row_stream_by_table({table.id: source})
    )

    cache_scans = []

    @contextmanager
    def mapped_source(*_args, **_kwargs):
        cache_scans.append(True)
        yield pa.Table.from_pylist(source)

    monkeypatch.setattr(cache_normalized, "mapped_source", mapped_source)
    monkeypatch.setattr(cache_normalized, "_SOURCE_PAGE_SIZE", 1)

    def cache_rows():
        return db_session.exec(
            select(EntityTimeSeriesCache).where(col(EntityTimeSeriesCache.mapping_id) == mapping_id)
        ).all()

    written = []
    original_row = rows._materialize_one_row

    def count_row(*args, **kwargs):
        written.append(kwargs["row_index"])
        return original_row(*args, **kwargs)

    monkeypatch.setattr(rows, "_materialize_one_row", count_row)
    original_cache = batching.MaterializedRowBatchWriter.build_time_series_cache

    def cache_then_interrupt(writer):
        original_checkpoint = writer.phase_checkpoint

        def page_checkpoint():
            original_checkpoint()
            if interrupt_cache and cache_rows():
                raise InterruptedCloseout()

        writer.phase_checkpoint = page_checkpoint
        try:
            original_cache(writer)
        finally:
            writer.phase_checkpoint = original_checkpoint

    monkeypatch.setattr(
        batching.MaterializedRowBatchWriter, "build_time_series_cache", cache_then_interrupt
    )

    def completion_events():
        return db_session.exec(
            select(DomainEvent).where(
                col(DomainEvent.project_id) == project.id,
                col(DomainEvent.verb) == "ontology.tabular.materialized",
            )
        ).all()

    def checkpoint():
        assert completion_events() == [], "a page commit must not publish terminal completion"
        previous = db_session.expire_on_commit
        db_session.expire_on_commit = False
        try:
            db_session.commit()
        finally:
            db_session.expire_on_commit = previous

    def materialize(existing_run=None):
        return tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            existing_run=existing_run,
            phase_checkpoint=checkpoint,
            deferred_terminal_state=MaterializationTerminalState(),
        )

    if interrupt_cache:
        with pytest.raises(InterruptedCloseout):
            materialize()
    else:
        materialize()  # Simulate worker death after projection returns, before terminal commit.
    db_session.rollback()
    run = db_session.exec(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping_id,
        )
    ).one()
    assert completion_events() == []
    cursor = db_session.get(TabularMaterializationRunCursor, run.id)
    assert cursor is not None and cursor.rows_committed == 2
    assert db_session.get(TabularMaterializationPreparationCursor, run.id) is not None
    committed_cache = {row.id: row.updated_at for row in cache_rows()}
    assert len(committed_cache) == (1 if interrupt_cache else 2)
    written.clear()
    monkeypatch.setattr(
        batching.MaterializedRowBatchWriter, "build_time_series_cache", original_cache
    )
    completed = materialize(run)
    assert completed.row_count == 2
    assert written == [], "late retry must not repeat any committed entity writes"
    assert len(cache_scans) == (2 if interrupt_cache else 1)
    db_session.commit()
    assert len(completion_events()) == 1
    assert db_session.get(TabularMaterializationRunCursor, run.id) is None
    assert db_session.get(TabularMaterializationPreparationCursor, run.id) is None
    contributions = db_session.exec(
        select(EntityTabularContribution).where(
            col(EntityTabularContribution.mapping_id) == mapping_id,
        )
    ).all()
    assert len(contributions) == 2
    entities = [db_session.get(Entity, row.entity_id) for row in contributions]
    assert {entity.properties["region"] for entity in entities} == {"North", "South"}
    assert {entity.properties["score"] for entity in entities} == {"5", "7"}
    cached = cache_rows()
    assert len(cached) == 2
    assert all(
        row.updated_at == committed_cache[row.id] for row in cached if row.id in committed_cache
    )
    assert sorted(row.value_number for row in cached) == [[3.0, 5.0], [7.0]]
    assert sorted(row.observed_at for row in cached) == [
        [datetime(2025, 1, 1)],
        [datetime(2025, 1, 1), datetime(2025, 1, 2)],
    ]
