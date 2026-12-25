"""Selection changes invalidate both durable preparation and row-prefix reuse."""

from contextlib import contextmanager
from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
import backend.modules.ontology.tabular_mapping.materialization.core as core
import backend.modules.ontology.tabular_mapping.materialization.prepared_resume as preparation
import backend.modules.ontology.tabular_mapping.materialization.rows as materialization_rows
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.input_plan import MaterializationInput
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.tests.integration.tabular.test_tabular_prepared_resume import _records
from backend.tests.integration.tabular.test_tabular_time_series_relationships import (
    _install_native_sql_helpers,  # noqa: F401
)
from backend.tests.support.row_stream_helpers import fake_row_stream
from backend.tests.unit.tabular.test_tabular_materialization_resume import (
    _ROWS,
    _FencedCheckpoint,
    _mapping_fixture,
    _WorkerKilled,
)

pytestmark = pytest.mark.integration


@pytest.mark.parametrize("changed_selection", [False, True])
def test_row_retry_uses_original_selection_token_at_materialization_callsite(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    changed_selection: bool,
) -> None:
    table, mapping = _mapping_fixture(db_session, project, suffix="-selection")
    token = ["delta:baseline:source:new_identities"]

    @contextmanager
    def inputs(*args: Any, **kwargs: Any):
        stream = fake_row_stream(_ROWS)
        stream.snapshot_token = token[0]
        yield MaterializationInput(stream)

    monkeypatch.setattr(core, "open_materialization_input", inputs)
    monkeypatch.setattr(core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 2)

    # Preparation is allowed to create a derived source without a token. The
    # row cursor must still receive the original selection from the call site.
    def prepare(*args: Any, **kwargs: Any):
        return RowSource.from_list(list(kwargs["source_rows"]))

    monkeypatch.setattr(core, "prepare_rows_with_durable_resume", prepare)
    calls: list[int] = []
    original = materialization_rows._materialize_one_row

    def count(*args: Any, **kwargs: Any):
        calls.append(kwargs["row_index"])
        return original(*args, **kwargs)

    monkeypatch.setattr(materialization_rows, "_materialize_one_row", count)

    def execute(checkpoint, existing_run=None):
        return tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=table.tenant_id,
            actor_id=project.owner_id,
            allow_stale_schema=True,
            existing_run=existing_run,
            phase_checkpoint=checkpoint,
        )

    with pytest.raises(_WorkerKilled):
        execute(_FencedCheckpoint(db_session, kill_after=1, mapping_id=mapping.id))
    db_session.rollback()
    db_session.expire_all()
    run = db_session.exec(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id
        )
    ).one()
    calls.clear()
    if changed_selection:
        token[0] = "transaction:source"
    completed = execute(_FencedCheckpoint(db_session, mapping_id=mapping.id), run)
    assert completed.status == "completed"
    assert calls == list(range(0 if changed_selection else 2, len(_ROWS)))


def test_prepared_retry_rebuilds_changed_selection_with_identical_head_and_count(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch
) -> None:
    table, mapping, run = _records(db_session, project, "aggregate_per_identity")
    validation = MappingValidation(
        entity_type="prepared_resume",
        identity_columns=["identity"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation="aggregate_per_identity",
    )
    records = [{"identity": str(i), "recency": 1, "value": i} for i in range(101)]
    source = RowSource.from_list(records)
    source.snapshot_token = "delta:baseline:source:new_identities"
    prepare_calls = []

    def prepare(*args: Any, **kwargs: Any):
        prepare_calls.append(1)
        return RowSource.from_list(list(kwargs["rows"]))

    monkeypatch.setattr(preparation, "prepare_materialization_rows", prepare)
    scratch = RunScratch(
        db_session, run_id=run.id, project_id=project.id, tenant_id=project.tenant_id
    )

    def execute(rows):
        return preparation.prepare_rows_with_durable_resume(
            db_session,
            run=run,
            mapping=mapping,
            datatable=table,
            validation=validation,
            source_rows=rows,
            scratch=scratch,
            phase_checkpoint=db_session.commit,
            deferred_terminal_state=None,
        )

    first = execute(source)
    assert list(first)[-1]["value"] == 100
    first.close()
    changed = RowSource.from_list([*records[:100], {**records[100], "value": 999}])
    changed.snapshot_token = "delta:baseline:source:affected_identities"
    rebuilt = execute(changed)
    assert list(rebuilt)[-1]["value"] == 999
    rebuilt.close()
    assert len(prepare_calls) == 2
