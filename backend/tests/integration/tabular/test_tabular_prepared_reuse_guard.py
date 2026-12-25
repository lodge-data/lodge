"""Committed source guards and generation retirement across independent transactions."""

from datetime import timedelta

import pytest
from sqlalchemy import delete, select

from backend.models.base import utcnow
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationPreparedRow
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.materialization.prepared_retry import (
    copy_failed_preparation,
)
from backend.tests.integration.tabular.test_tabular_prepared_retry import (
    _prepared_attempt,
)
from backend.tests.integration.tabular.test_tabular_prepared_retry import (
    committed_project as committed_project,
)
from backend.tests.integration.tabular.test_tabular_prepared_retry import (
    db_session as db_session,
)
from backend.tests.integration.tabular.test_tabular_prepared_retry import (
    project as project,
)


def test_source_run_guard_prevents_reclamation_between_copy_commits(db_session, project):
    from sqlmodel import Session

    from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
        delete_terminal_scratch_batch,
    )

    prior, current, _, cursor = _prepared_attempt(db_session, project, 5_001)
    checkpoints = []

    def checkpoint():
        db_session.commit()
        with Session(db_session.get_bind().engine) as reaper:
            assert delete_terminal_scratch_batch(reaper, batch_size=10_000) == 0
            reaper.commit()
        checkpoints.append(True)

    assert (
        copy_failed_preparation(
            db_session,
            run=current,
            cursor=cursor,
            source_transaction_id=current.source_transaction_id,
            phase_checkpoint=checkpoint,
            progress_callback=None,
        )
        == 5_001
    )
    assert len(checkpoints) == 2
    prior.updated_at = utcnow() - timedelta(days=2)
    db_session.add(prior)
    db_session.commit()
    with Session(db_session.get_bind().engine) as reaper:
        assert delete_terminal_scratch_batch(reaper, batch_size=10_000) == 5_001
        reaper.commit()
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
        == 5_001
    )


def test_reuse_skips_source_already_owned_by_reaper(db_session, project):
    from sqlmodel import Session

    prior, current, _, cursor = _prepared_attempt(db_session, project)
    with Session(db_session.get_bind().engine) as reaper:
        reaper.execute(
            select(TabularOntologyMaterializationRun)
            .where(TabularOntologyMaterializationRun.id == prior.id)
            .with_for_update(key_share=True)
        ).one()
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


def test_late_source_hole_is_detected_before_first_copy(db_session, project):
    prior, current, _, cursor = _prepared_attempt(db_session, project, 5_001)
    db_session.execute(
        delete(TabularMaterializationPreparedRow).where(
            TabularMaterializationPreparedRow.run_id == prior.id,
            TabularMaterializationPreparedRow.ordinal == 5_000,
        )
    )
    db_session.commit()
    checkpoints = []
    with pytest.raises(RuntimeError, match="ledger is incomplete"):
        copy_failed_preparation(
            db_session,
            run=current,
            cursor=cursor,
            source_transaction_id=current.source_transaction_id,
            phase_checkpoint=lambda: checkpoints.append(True),
            progress_callback=None,
        )
    assert checkpoints == []
    assert (
        list(
            db_session.scalars(
                select(TabularMaterializationPreparedRow.ordinal).where(
                    TabularMaterializationPreparedRow.run_id == current.id,
                )
            )
        )
        == []
    )


@pytest.mark.parametrize("fail_retirement", [False, True])
def test_incomplete_copy_retires_generation_without_deleting_on_worker(
    db_session, project, monkeypatch, fail_retirement
):
    from sqlalchemy import func

    from backend.models.tables.data_tables import DataTable
    from backend.models.tables.tabular_ontology import (
        TabularMaterializationPreparationCursor,
        TabularOntologyMapping,
    )
    from backend.modules.ontology.tabular_mapping.common import MappingValidation
    from backend.modules.ontology.tabular_mapping.materialization import prepared_resume
    from backend.modules.ontology.tabular_mapping.materialization.prepared_retry import (
        IncompletePreparedRetry,
    )
    from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
    from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
    from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
        delete_terminal_scratch_batch,
    )

    _, current, published, _ = _prepared_attempt(db_session, project)
    table = db_session.get(DataTable, current.datatable_id)
    mapping = db_session.get(TabularOntologyMapping, current.mapping_id)
    source = RowSource.from_list([{"identity": str(i)} for i in range(3)])
    validation = MappingValidation(
        entity_type="item",
        identity_columns=["identity"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation="latest_per_identity",
    )
    monkeypatch.setattr(
        prepared_resume,
        "_source_context",
        lambda *args: (published.stream_fingerprint, published.head_row_keys_checksum),
    )
    monkeypatch.setattr(
        prepared_resume, "prepare_materialization_rows", lambda *args, **kwargs: source
    )
    copied_generation = []
    stages = []

    def partial_copy(session, *, cursor, **kwargs):
        copied_generation.append(cursor.generation)
        session.add(
            TabularMaterializationPreparedRow(
                run_id=current.id,
                generation=cursor.generation,
                ordinal=0,
                payload={"partial": True},
            )
        )
        session.commit()
        raise IncompletePreparedRetry("injected interrupted legacy copy")

    monkeypatch.setattr(prepared_resume, "copy_failed_preparation", partial_copy)

    def checkpoint():
        if fail_retirement and stages and stages[-1] == "discarding_incomplete_preparation":
            db_session.rollback()
            raise RuntimeError("cancel requested during checkpoint")
        db_session.commit()

    def prepare():
        return prepared_resume.prepare_rows_with_durable_resume(
            db_session,
            run=current,
            mapping=mapping,
            datatable=table,
            validation=validation,
            source_rows=source,
            scratch=RunScratch(db_session, run_id=current.id),
            phase_checkpoint=checkpoint,
            deferred_terminal_state=None,
            progress_callback=lambda stage, *_: stages.append(stage),
        )

    if fail_retirement:
        with pytest.raises(RuntimeError, match="cancel requested"):
            prepare()
    else:
        assert list(prepare()) == [{"identity": str(i)} for i in range(3)]
    cursor = db_session.get(TabularMaterializationPreparationCursor, current.id)
    db_session.refresh(cursor)
    assert "discarding_incomplete_preparation" in stages
    assert (
        db_session.scalar(
            select(func.count())
            .select_from(TabularMaterializationPreparedRow)
            .where(
                TabularMaterializationPreparedRow.run_id == current.id,
                TabularMaterializationPreparedRow.generation == copied_generation[0],
            )
        )
        == 1
    )  # No synchronous cleanup DELETE on the worker.
    if fail_retirement:
        assert cursor.generation == copied_generation[0]
        assert not cursor.preparation_complete
    else:
        assert cursor.generation != copied_generation[0]
        assert cursor.preparation_complete
        # Retired preparation remains while this worker owns the run.
        delete_terminal_scratch_batch(db_session, batch_size=100)
        assert (
            db_session.scalar(
                select(func.count())
                .select_from(TabularMaterializationPreparedRow)
                .where(
                    TabularMaterializationPreparedRow.run_id == current.id,
                    TabularMaterializationPreparedRow.generation == copied_generation[0],
                )
            )
            == 1
        )
        current.status = "queued"
        current.lease_token = None
        db_session.add(current)
        db_session.commit()
        delete_terminal_scratch_batch(db_session, batch_size=100)
        db_session.commit()
        assert (
            db_session.scalar(
                select(func.count())
                .select_from(TabularMaterializationPreparedRow)
                .where(
                    TabularMaterializationPreparedRow.run_id == current.id,
                    TabularMaterializationPreparedRow.generation == copied_generation[0],
                )
            )
            == 0
        )
        assert (
            db_session.scalar(
                select(func.count())
                .select_from(TabularMaterializationPreparedRow)
                .where(
                    TabularMaterializationPreparedRow.run_id == current.id,
                    TabularMaterializationPreparedRow.generation == cursor.generation,
                )
            )
            == 3
        )
