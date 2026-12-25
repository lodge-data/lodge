"""Durable exact-match reuse for true join-table relationship retries."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import delete, func, select
from sqlmodel import Session, col

from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_materialization_scratch import (
    TabularMaterializationJoinPreparationCursor,
    TabularMaterializationPreparedJoinMatch,
)
from backend.models.tables.tabular_ontology import (
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.common import MappingValidationError, _json_hash
from backend.modules.ontology.tabular_mapping.materialization import (
    join_match_context,
    join_match_resume,
    join_target_loader,
)
from backend.modules.ontology.tabular_mapping.materialization.join_match_resume import (
    prepare_or_replay_join_matches,
)
from backend.modules.ontology.tabular_mapping.materialization.join_targets import JoinTargetStore
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
)
from backend.tests.support.worker_scratch import db_session as db_session

pytestmark = pytest.mark.integration


class _WorkerKilled(RuntimeError):
    pass


class _KillBeforeSecondRowBatchCommit:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.committed_row_batches = 0

    def __call__(self) -> None:
        from backend.models.tables.tabular_ontology import TabularMaterializationRunCursor

        cursor = next(
            iter(
                self.session.scalars(
                    select(TabularMaterializationRunCursor).order_by(
                        col(TabularMaterializationRunCursor.updated_at).desc()
                    )
                )
            ),
            None,
        )
        if cursor is not None and cursor.rows_committed > 0:
            if self.committed_row_batches == 1:
                raise _WorkerKilled("killed before second row-batch commit")
            self.committed_row_batches += 1
        self.session.commit()


def _pin_transaction(session: Session, table: DataTable, *, key: str) -> uuid.UUID:
    transaction = DataTableTransaction(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        project_branch_id=table.project_branch_id,
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key=f"tests/{table.id}/{key}.parquet",
        row_count=table.row_count,
        effective_row_count=table.row_count,
        committed_at=utcnow(),
        schema_snapshot=table.columns,
        idempotency_key=key,
    )
    session.add(transaction)
    session.flush()
    table.live_transaction_id = transaction.id
    session.add(table)
    session.commit()
    return transaction.id


def _fixture(session: Session, project: Project) -> dict[str, Any]:
    target_table = _datatable(
        session,
        project,
        name="Durable join targets",
        columns=_columns("target_id", "name"),
        pk_columns=["target_id"],
        row_count=2,
    )
    target_mapping = _mapping(
        session,
        target_table,
        entity_type="durable_join_target",
        identity_columns=["target_id"],
        name_column="name",
    )
    join_table = _datatable(
        session,
        project,
        name="Durable join links",
        columns=_columns("source_id", "target_id", "start", "end"),
        row_count=3,
    )
    source_table = _datatable(
        session,
        project,
        name="Durable join sources",
        columns=_columns("source_id", "name"),
        pk_columns=["source_id"],
        row_count=2,
    )
    relationship = {
        "relationship_type": "durably_targets",
        "source_columns": ["source_id"],
        "target_mapping_id": str(target_mapping.id),
        "target_identity_columns": ["target_id"],
        "target_entity_type": "durable_join_target",
        "join_table_id": str(join_table.id),
        "join_source_columns": ["source_id"],
        "join_target_columns": ["target_id"],
        "valid_from_column": "start",
        "valid_to_column": "end",
    }
    source_mapping = _mapping(
        session,
        source_table,
        entity_type="durable_join_source",
        identity_columns=["source_id"],
        name_column="name",
        relationship_mappings=[relationship],
    )
    source_tx = _pin_transaction(session, source_table, key="source-v1")
    join_tx = _pin_transaction(session, join_table, key="join-v1")
    _pin_transaction(session, target_table, key="target-v1")
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=source_table.id,
        mapping_id=source_mapping.id,
        schema_fingerprint=source_mapping.schema_fingerprint,
        status="running",
    )
    session.add(run)
    session.commit()
    return {
        "source_table": source_table,
        "source_mapping": source_mapping,
        "source_tx": source_tx,
        "join_table": join_table,
        "join_tx": join_tx,
        "target_mapping": target_mapping,
        "relationship": relationship,
        "run": run,
    }


def _source_rows(fixture: dict[str, Any]) -> RowSource:
    rows = RowSource.from_list(
        [
            {"source_id": "s1", "name": "first observation"},
            {"source_id": "s1", "name": "second observation"},
        ]
    )
    rows.snapshot_token = f"transaction:{fixture['source_table'].live_transaction_id}"
    return rows


def _builder(fixture: dict[str, Any], calls: list[int]):
    join_rows = [
        {"source_id": "s1", "target_id": "t1", "start": "2020", "end": "2021"},
        {"source_id": "s1", "target_id": "t1", "start": "2023", "end": "2024"},
        {"source_id": "s1", "target_id": "t2", "start": None, "end": None},
    ]

    def build() -> JoinTargetStore:
        calls.append(1)
        store = JoinTargetStore({0: fixture["relationship"]})
        table = fixture["join_table"]
        store.record_input_snapshot(table.id, f"transaction:{table.live_transaction_id}")
        store.add_join_rows([0], join_rows)
        store.add_source_row(0, {"source_id": "s1"})
        store.add_source_row(1, {"source_id": "s1"})
        store.build()
        return store

    return build


def _prepare(
    session: Session,
    fixture: dict[str, Any],
    rows: RowSource,
    build: Any,
    *,
    checkpoint: Any = None,
    progress: Any = None,
) -> JoinTargetStore:
    return prepare_or_replay_join_matches(
        session,
        run=fixture["run"],
        source_mapping=fixture["source_mapping"],
        source_datatable=fixture["source_table"],
        target_mappings=[(0, fixture["target_mapping"])],
        relationships={0: fixture["relationship"]},
        rows=rows,
        scratch=RunScratch(session, run_id=fixture["run"].id),
        phase_checkpoint=checkpoint or session.commit,
        build_store=build,
        progress_callback=progress,
        stage_timings_sec={},
    )


def _identity_interval_rows(store: JoinTargetStore) -> list[tuple[int, str, Any]]:
    output = []
    cursor = store.cursor(0)
    for source_ordinal in (0, 1):
        output.extend(
            (source_ordinal, _json_hash(identity), interval)
            for identity, _target, interval in cursor.records(source_ordinal)
        )
    return output


def test_completed_generation_replays_exact_ordinals_identities_and_intervals(
    db_session: Session, project: Project
) -> None:
    fixture = _fixture(db_session, project)
    rows = _source_rows(fixture)
    calls: list[int] = []
    first = _prepare(db_session, fixture, rows, _builder(fixture, calls))
    try:
        expected = _identity_interval_rows(first)
    finally:
        first.close()
    replayed = _prepare(db_session, fixture, rows, _builder(fixture, calls))
    try:
        assert _identity_interval_rows(replayed) == expected
    finally:
        replayed.close()
    assert len(calls) == 1
    assert len(expected) == 4
    assert {row[0] for row in expected} == {0, 1}
    assert {row[2] for row in expected} == {
        (
            datetime(2020, 1, 1, tzinfo=timezone.utc),
            datetime(2024, 12, 31, 23, 59, 59, 999999, tzinfo=timezone.utc),
        ),
        (None, None),
    }


def test_partial_or_truncated_generation_is_never_reused(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    fixture = _fixture(db_session, project)
    rows = _source_rows(fixture)
    calls: list[int] = []
    monkeypatch.setattr(join_match_resume, "_PAGE_ROWS", 1)

    def kill_after_first_match() -> None:
        db_session.commit()
        count = db_session.scalar(
            select(func.count()).select_from(TabularMaterializationPreparedJoinMatch)
        )
        cursor = db_session.get(TabularMaterializationJoinPreparationCursor, fixture["run"].id)
        if count == 1 and cursor is not None and not cursor.preparation_complete:
            raise RuntimeError("worker killed during match publication")

    with pytest.raises(RuntimeError, match="worker killed"):
        _prepare(
            db_session,
            fixture,
            rows,
            _builder(fixture, calls),
            checkpoint=kill_after_first_match,
        )
    db_session.rollback()
    completed = _prepare(db_session, fixture, rows, _builder(fixture, calls))
    completed.close()
    assert len(calls) == 2

    db_session.execute(delete(TabularMaterializationPreparedJoinMatch))
    db_session.commit()
    rebuilt = _prepare(db_session, fixture, rows, _builder(fixture, calls))
    rebuilt.close()
    assert len(calls) == 3


def test_snapshot_pointer_changes_invalidate_and_preopened_source_fails_closed(
    db_session: Session, project: Project
) -> None:
    fixture = _fixture(db_session, project)
    rows = _source_rows(fixture)
    calls: list[int] = []
    first = _prepare(db_session, fixture, rows, _builder(fixture, calls))
    first.close()

    _pin_transaction(db_session, fixture["join_table"], key="join-v2")
    refreshed_rows = _source_rows(fixture)
    rebuilt = _prepare(db_session, fixture, refreshed_rows, _builder(fixture, calls))
    rebuilt.close()
    assert len(calls) == 2

    stale_rows = _source_rows(fixture)
    _pin_transaction(db_session, fixture["source_table"], key="source-v2")
    with pytest.raises(MappingValidationError, match="changed after its row stream opened"):
        _prepare(db_session, fixture, stale_rows, _builder(fixture, calls))
    assert len(calls) == 2


def test_context_fingerprint_observes_external_commit_despite_identity_map_cache(
    db_session: Session, project: Project
) -> None:
    fixture = _fixture(db_session, project)
    rows = _source_rows(fixture)
    context = {
        "source_mapping": fixture["source_mapping"],
        "source_datatable": fixture["source_table"],
        "target_mappings": [(0, fixture["target_mapping"])],
        "relationships": {0: fixture["relationship"]},
        "rows": rows,
    }
    before = join_match_context.join_match_context_fingerprint(db_session, **context)
    cached_pointer = fixture["join_table"].live_transaction_id

    with Session(db_session.get_bind()) as external_session:
        external_table = external_session.get(DataTable, fixture["join_table"].id)
        assert external_table is not None
        _pin_transaction(external_session, external_table, key="join-external-v2")

    assert fixture["join_table"].live_transaction_id == cached_pointer
    after = join_match_context.join_match_context_fingerprint(db_session, **context)
    assert after != before


def test_replay_installs_cancellation_probe_before_duckdb_import(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = _fixture(db_session, project)
    rows = _source_rows(fixture)
    first = _prepare(db_session, fixture, rows, _builder(fixture, []))
    first.close()
    original_load = JoinTargetStore.load_prepared_matches
    probe_was_installed = False

    def require_probe(store: JoinTargetStore, *args: Any, **kwargs: Any) -> int:
        nonlocal probe_was_installed
        probe_was_installed = store._cancellation_probe is not None
        return original_load(store, *args, **kwargs)

    monkeypatch.setattr(JoinTargetStore, "load_prepared_matches", require_probe)
    replayed = _prepare(
        db_session,
        fixture,
        rows,
        _builder(fixture, []),
        progress=lambda _stage, _current, _total: None,
    )
    replayed.close()
    assert probe_was_installed


def test_cross_scope_join_table_is_rejected_by_the_metadata_query(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    fixture = _fixture(db_session, project)
    other_project = Project(
        tenant_id=project.tenant_id,
        owner_id=project.owner_id,
        name="Other join project",
    )
    db_session.add(other_project)
    db_session.flush()
    fixture["join_table"].project_id = other_project.id
    db_session.add(fixture["join_table"])
    db_session.commit()
    monkeypatch.setattr(join_match_context, "_ensure_same_tabular_scope", lambda **_kwargs: None)
    monkeypatch.setattr(join_target_loader, "_ensure_same_tabular_scope", lambda **_kwargs: None)
    calls: list[int] = []

    with pytest.raises(MappingValidationError, match="was not found"):
        _prepare(
            db_session,
            fixture,
            _source_rows(fixture),
            _builder(fixture, calls),
        )
    assert not calls
