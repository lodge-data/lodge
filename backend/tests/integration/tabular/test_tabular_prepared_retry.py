"""A new attempt reuses only matching, complete immutable preparation."""

import uuid

import pytest
from sqlalchemy import delete, select

from backend.models.base import utcnow
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationPreparedRow
from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularOntologyMaterializationRun,
)
from backend.models.tables.transactions import DataTableTransaction
from backend.modules.ontology.tabular_mapping.materialization.prepared_retry import (
    copy_failed_preparation,
)
from backend.tests.integration.tabular.test_materialization_preparation_progress_lock import (
    committed_project as committed_project,
)
from backend.tests.integration.tabular.test_tabular_prepared_resume import _records

pytestmark = pytest.mark.integration


@pytest.fixture
def db_session(committed_project):
    return committed_project[0]


@pytest.fixture
def project(committed_project):
    return committed_project[1]


def _prepared_attempt(session, project, count=3):
    table, mapping, prior = _records(session, project, "latest_per_identity")
    transaction = DataTableTransaction(
        datatable_id=table.id,
        transaction_type="snapshot",
        parquet_object_key="retry.parquet",
        row_count=count,
        effective_row_count=count,
        committed_at=utcnow(),
        schema_snapshot=[],
        idempotency_key=str(uuid.uuid4()),
    )
    session.add(transaction)
    session.flush()
    prior.source_transaction_id = transaction.id
    prior.status = "failed"
    session.add(prior)
    current = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
        source_transaction_id=transaction.id,
    )
    session.add(current)
    session.flush()
    cursors = [
        TabularMaterializationPreparationCursor(
            run_id=run.id,
            generation=uuid.uuid4(),
            aggregation="latest_per_identity",
            prepared_row_count=count if complete else 0,
            preparation_complete=complete,
            stream_fingerprint="exact-config-and-snapshot",
            head_row_keys_checksum="exact-head",
        )
        for run, complete in [(prior, True), (current, False)]
    ]
    session.add_all(cursors)
    session.flush()
    session.add_all(
        [
            TabularMaterializationPreparedRow(
                run_id=prior.id,
                generation=cursors[0].generation,
                ordinal=i,
                payload={"identity": str(i), "value": i},
            )
            for i in range(count)
        ]
    )
    session.commit()
    return prior, current, cursors[0], cursors[1]


def test_retry_copies_every_page_and_owns_its_payloads(db_session, project):
    prior, current, _, cursor = _prepared_attempt(db_session, project, 5_001)
    progress = []
    assert (
        copy_failed_preparation(
            db_session,
            run=current,
            cursor=cursor,
            source_transaction_id=current.source_transaction_id,
            phase_checkpoint=db_session.commit,
            progress_callback=lambda *args: progress.append(args),
        )
        == 5_001
    )
    db_session.execute(
        delete(TabularMaterializationPreparedRow).where(
            TabularMaterializationPreparedRow.run_id == prior.id,
        )
    )
    db_session.commit()
    copied = list(
        db_session.scalars(
            select(TabularMaterializationPreparedRow)
            .where(
                TabularMaterializationPreparedRow.run_id == current.id,
            )
            .order_by(TabularMaterializationPreparedRow.ordinal)
        )
    )
    assert [row.payload for row in copied] == [
        {"identity": str(i), "value": i} for i in range(5_001)
    ]
    assert progress == [
        ("checking_prepared_rows", 0, None),
        ("reusing_prepared_rows", 0, 5_001),
        ("reusing_prepared_rows", 5_000, 5_001),
        ("reusing_prepared_rows", 5_001, 5_001),
    ]
    assert not cursor.preparation_complete  # Caller publishes only after successful copy.


@pytest.mark.parametrize("mismatch", ["fingerprint", "head", "incomplete", "completed", "mutable"])
def test_retry_rejects_nonmatching_or_unpublished_preparation(db_session, project, mismatch):
    prior, current, published, cursor = _prepared_attempt(db_session, project)
    if mismatch == "fingerprint":
        cursor.stream_fingerprint = "changed-config"
    elif mismatch == "head":
        cursor.head_row_keys_checksum = "changed-head"
    elif mismatch == "incomplete":
        published.preparation_complete = False
    elif mismatch == "completed":
        prior.status = "completed"
    else:
        current.source_transaction_id = None
    db_session.add_all([prior, current, published, cursor])
    db_session.commit()
    assert (
        copy_failed_preparation(
            db_session,
            run=current,
            cursor=cursor,
            source_transaction_id=current.source_transaction_id,
            phase_checkpoint=db_session.commit,
            progress_callback=None,
        )
        is None
    )


def test_retry_never_publishes_a_ledger_with_missing_rows(db_session, project):
    prior, current, _, cursor = _prepared_attempt(db_session, project)
    db_session.execute(
        delete(TabularMaterializationPreparedRow).where(
            TabularMaterializationPreparedRow.run_id == prior.id,
            TabularMaterializationPreparedRow.ordinal == 1,
        )
    )
    db_session.commit()
    with pytest.raises(RuntimeError, match="ledger is incomplete"):
        copy_failed_preparation(
            db_session,
            run=current,
            cursor=cursor,
            source_transaction_id=current.source_transaction_id,
            phase_checkpoint=db_session.commit,
            progress_callback=None,
        )
    db_session.rollback()
    assert not cursor.preparation_complete
    assert (
        list(
            db_session.scalars(
                select(TabularMaterializationPreparedRow).where(
                    TabularMaterializationPreparedRow.run_id == current.id,
                )
            )
        )
        == []
    )


@pytest.mark.parametrize("damaged", [False, True])
def test_runtime_preparation_reuses_complete_cache_and_rebuilds_damaged_cache(
    db_session, project, monkeypatch, damaged
):
    from backend.models.tables.data_tables import DataTable
    from backend.models.tables.tabular_ontology import TabularOntologyMapping
    from backend.modules.ontology.tabular_mapping.common import MappingValidation
    from backend.modules.ontology.tabular_mapping.materialization import prepared_resume
    from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
    from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
    from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch

    _, current, published, _ = _prepared_attempt(db_session, project)
    table = db_session.get(DataTable, current.datatable_id)
    mapping = db_session.get(TabularOntologyMapping, current.mapping_id)
    table.live_transaction_id = current.source_transaction_id
    source = RowSource.from_list([{"identity": str(i), "value": i} for i in range(3)])
    source._stage_timings = StageTimings()
    validation = MappingValidation(
        entity_type="item",
        identity_columns=["identity"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation="latest_per_identity",
    )
    published.stream_fingerprint, published.head_row_keys_checksum = (
        prepared_resume._source_context(
            mapping,
            table,
            validation,
            source,
        )
    )
    db_session.add_all([table, published])
    db_session.commit()
    if damaged:
        db_session.execute(
            delete(TabularMaterializationPreparedRow).where(
                TabularMaterializationPreparedRow.run_id == published.run_id,
                TabularMaterializationPreparedRow.ordinal == 1,
            )
        )
        db_session.commit()
    monkeypatch.setattr(
        prepared_resume,
        "prepare_materialization_rows",
        lambda *args, **kwargs: (
            source if damaged else pytest.fail("retry recomputed prepared inputs")
        ),
    )
    prepared = prepared_resume.prepare_rows_with_durable_resume(
        db_session,
        run=current,
        mapping=mapping,
        datatable=table,
        validation=validation,
        source_rows=source,
        scratch=RunScratch(
            db_session, run_id=current.id, project_id=project.id, tenant_id=project.tenant_id
        ),
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=None,
    )
    assert list(prepared) == [{"identity": str(i), "value": i} for i in range(3)]
    if damaged:
        assert (
            source._stage_timings.item_counts["runtime.prepared_rows_prior_attempt_incomplete"] == 1
        )
        assert "runtime.prepared_rows_prior_attempt_hit" not in source._stage_timings
    else:
        assert source._stage_timings.item_counts["runtime.prepared_rows_prior_attempt_hit"] == 3


def test_cancelled_copy_keeps_cursor_unpublished(db_session, project):
    _, current, _, cursor = _prepared_attempt(db_session, project, 5_001)

    def cancel_after_first_page(_stage, done, _total):
        if done == 5_000:
            raise RuntimeError("cancel requested")

    with pytest.raises(RuntimeError, match="cancel requested"):
        copy_failed_preparation(
            db_session,
            run=current,
            cursor=cursor,
            source_transaction_id=current.source_transaction_id,
            phase_checkpoint=db_session.commit,
            progress_callback=cancel_after_first_page,
        )
    from sqlmodel import Session

    from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
        delete_terminal_scratch_batch,
    )

    with Session(db_session.get_bind().engine) as reaper:
        # The failed source remains available throughout its retry window.
        assert delete_terminal_scratch_batch(reaper, batch_size=10_000) == 0
        reaper.commit()
    assert not cursor.preparation_complete
    assert (
        len(
            list(
                db_session.scalars(
                    select(TabularMaterializationPreparedRow.ordinal).where(
                        TabularMaterializationPreparedRow.run_id == current.id,
                    )
                )
            )
        )
        == 5_000
    )


@pytest.mark.parametrize(
    "field",
    [
        "tenant_id",
        "project_id",
        "project_branch_id",
        "mapping_id",
        "datatable_id",
        "source_transaction_id",
    ],
)
def test_retry_rejects_cross_scope_inputs(db_session, project, field):
    _, current, _, cursor = _prepared_attempt(db_session, project)
    source_transaction_id = current.source_transaction_id
    requested = current.model_copy(update={field: uuid.uuid4()})
    assert (
        copy_failed_preparation(
            db_session,
            run=requested,
            cursor=cursor,
            source_transaction_id=source_transaction_id,
            phase_checkpoint=db_session.commit,
            progress_callback=None,
        )
        is None
    )
    assert (
        list(
            db_session.scalars(
                select(TabularMaterializationPreparedRow).where(
                    TabularMaterializationPreparedRow.run_id == current.id,
                )
            )
        )
        == []
    )


def test_retry_rejects_changed_open_source_snapshot(db_session, project):
    _, current, _, cursor = _prepared_attempt(db_session, project)
    assert (
        copy_failed_preparation(
            db_session,
            run=current,
            cursor=cursor,
            source_transaction_id=uuid.uuid4(),
            phase_checkpoint=db_session.commit,
            progress_callback=None,
        )
        is None
    )
