"""Prepared reuse must reject partial scratch generations without row loss."""

import uuid
from datetime import timedelta

import pytest
from sqlalchemy import delete, func
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.projects.projects import Project
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationPreparedRow
from backend.models.tables.tabular_ontology import (
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
)
from backend.models.tables.tabular_property_index import (
    TabularOntologyPropertyIndexRun,  # noqa: F401
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization import prepared_resume
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.tests.integration.tabular.test_tabular_prepared_resume import _records

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("missing", [0, 1, 2])
def test_partial_preparation_rebuilds_and_invalidates_row_checkpoint(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, missing: int
) -> None:
    table, mapping, run = _records(db_session, project, "latest_per_identity")
    rows = [{"identity": str(i), "recency": i, "value": i} for i in range(3)]
    source = RowSource.from_list(rows)
    validation = MappingValidation(
        entity_type="example",
        identity_columns=["identity"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation="latest_per_identity",
    )
    calls = []

    def prepare(*_args, **_kwargs):
        calls.append(True)
        return RowSource.from_list(rows)

    monkeypatch.setattr(prepared_resume, "prepare_materialization_rows", prepare)
    args = dict(
        run=run,
        mapping=mapping,
        datatable=table,
        validation=validation,
        source_rows=source,
        scratch=RunScratch(db_session, run_id=run.id),
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=None,
    )
    first = prepared_resume.prepare_rows_with_durable_resume(db_session, **args)
    assert list(first) == rows
    cursor = db_session.get(TabularMaterializationPreparationCursor, run.id)
    assert cursor is not None
    original_generation = cursor.generation
    db_session.add(
        TabularMaterializationRunCursor(
            run_id=run.id,
            rows_committed=2,
            batch_seq=1,
            stream_fingerprint="a" * 64,
            head_row_keys_checksum="b" * 64,
            scratch_generation=uuid.uuid4(),
        )
    )
    run.rows_processed = 2
    db_session.add(run)
    db_session.execute(
        delete(TabularMaterializationPreparedRow).where(
            col(TabularMaterializationPreparedRow.run_id) == run.id,
            col(TabularMaterializationPreparedRow.generation) == original_generation,
            col(TabularMaterializationPreparedRow.ordinal) == missing,
        )
    )
    db_session.commit()
    assert not prepared_resume._published_rows_exist(db_session, cursor)
    with pytest.raises(RuntimeError, match="incomplete"):
        list(first)
    with pytest.raises(RuntimeError, match="incomplete"):
        first.take_rows([missing])

    rebuilt = prepared_resume.prepare_rows_with_durable_resume(db_session, **args)
    assert list(rebuilt) == rows
    assert len(calls) == 2
    db_session.refresh(run)
    assert run.rows_processed == 0
    db_session.expire_all()
    replacement = db_session.get(TabularMaterializationPreparationCursor, run.id)
    row_cursor = db_session.get(TabularMaterializationRunCursor, run.id)
    assert replacement is not None and replacement.generation != original_generation
    assert row_cursor is not None and row_cursor.stream_fingerprint == ""

    # Retiring a generation must not synchronously erase its payloads.
    old_rows = select(func.count()).select_from(TabularMaterializationPreparedRow).where(
        col(TabularMaterializationPreparedRow.run_id) == run.id,
        col(TabularMaterializationPreparedRow.generation) == original_generation,
    )
    assert db_session.scalar(old_rows) == 2
    from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
        delete_terminal_scratch_batch,
    )

    run.status = "failed"
    run.lease_token = None
    db_session.add(run)
    db_session.commit()
    assert delete_terminal_scratch_batch(db_session, batch_size=10) == 2
    db_session.commit()
    assert db_session.scalar(old_rows) == 0
    db_session.refresh(replacement)
    assert replacement.preparation_complete
    assert list(rebuilt) == rows


def test_reaper_marks_partial_preparation_unpublished(
    db_session: Session,
    project: Project,
) -> None:
    from backend.modules.ontology.tabular_mapping.materialization.scratch_reclamation import (
        delete_terminal_scratch_batch,
    )

    _table, _mapping, run = _records(db_session, project, "latest_per_identity")
    generation = uuid.uuid4()
    cursor = TabularMaterializationPreparationCursor(
        run_id=run.id,
        generation=generation,
        aggregation="latest_per_identity",
        preparation_complete=True,
        prepared_row_count=3,
        stream_fingerprint="a" * 64,
        head_row_keys_checksum="b" * 64,
    )
    db_session.add(cursor)
    for ordinal in range(3):
        db_session.add(
            TabularMaterializationPreparedRow(
                run_id=run.id,
                generation=generation,
                ordinal=ordinal,
                payload={"identity": str(ordinal)},
            )
        )
    run.status = "failed"
    run.completed_at = utcnow() - timedelta(days=2)
    db_session.add(run)
    db_session.commit()
    assert delete_terminal_scratch_batch(db_session, batch_size=1) == 1
    db_session.commit()
    db_session.refresh(cursor)
    assert cursor.preparation_complete is False
    assert not prepared_resume._published_rows_exist(db_session, cursor)
