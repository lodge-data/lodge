"""Property-shard progress persists through an independent, unblocked connection."""

import uuid
from contextlib import contextmanager

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.models.tables.tabular_ontology import TabularOntologyMaterializationRun
from backend.modules.ontology.projection.materialization_progress import MaterializationProgress
from backend.modules.ontology.tabular_mapping.common import MappingValidation
from backend.modules.ontology.tabular_mapping.materialization.prepared_resume import (
    prepare_rows_with_durable_resume,
)
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    PREPARED_TIME_SERIES_SHADOWS,
)
from backend.tests.integration.tabular.test_materialization_preparation_progress_lock import (
    committed_project,  # noqa: F401 - shared real-connection fixture
)
from backend.tests.integration.tabular.test_tabular_prepared_resume import _records

pytestmark = pytest.mark.integration


def test_durable_shadow_shards_publish_without_holding_run_lock(engine, committed_project):  # noqa: F811
    session, project = committed_project
    table, mapping, run = _records(session, project, "time_series")
    token = uuid.uuid4()
    run.lease_token = token
    session.add(run)
    session.commit()
    run_id = run.id

    @contextmanager
    def factory():
        with Session(engine) as independent:
            independent.execute(text("SET LOCAL statement_timeout = '500ms'"))
            yield independent

    clock = iter(range(0, 10_000, 6))
    publisher = MaterializationProgress(
        factory, run_id=run_id, lease_token=token, clock=lambda: next(clock)
    )
    reports = []

    def progress(stage, completed, total):
        if stage == "reducing_time_series_properties":
            with factory() as independent:
                independent.execute(
                    text(
                        "SELECT id FROM tabular_ontology_materialization_runs "
                        "WHERE id=:id FOR UPDATE NOWAIT"
                    ),
                    {"id": run_id},
                ).one()
        publisher.report(stage, completed, total)
        if stage == "reducing_time_series_properties":
            with factory() as independent:
                persisted = independent.get(TabularOntologyMaterializationRun, run_id)
                assert persisted.phase_progress["completed"] == completed
                assert persisted.phase_progress["total"] == 257
                assert persisted.rows_processed == 0
            reports.append((completed, total))

    source = RowSource.from_list(
        [
            {"identity": "a", "recency": 1, "value": 2},
            {"identity": "a", "recency": 2, "value": 4},
            {"identity": "b", "recency": 3, "value": 8},
        ]
    )
    validation = MappingValidation(
        entity_type="prepared_resume",
        identity_columns=["identity"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation="time_series",
        time_series_properties=[
            {
                "property": f"p{i}",
                "timestamp_column": "recency",
                "value_column": "value",
                "value_type": "number",
                "shadow": "mean",
            }
            for i in range(257)
        ],
    )
    scratch = RunScratch(session, run_id=run_id, project_id=project.id, tenant_id=project.tenant_id)
    args = dict(
        run=run,
        mapping=mapping,
        datatable=table,
        validation=validation,
        source_rows=source,
        scratch=scratch,
        phase_checkpoint=session.commit,
        deferred_terminal_state=None,
        progress_callback=progress,
    )
    prepared = prepare_rows_with_durable_resume(session, **args)
    try:
        values = {row["identity"]: row[PREPARED_TIME_SERIES_SHADOWS] for row in prepared}
        assert values == {
            identity: {f"p{i}": value for i in range(257)}
            for identity, value in (("a", 3), ("b", 8))
        }
        assert {completed for completed, _ in reports} == {0, 128, 256, 257}
        before_replay = list(reports)
        replay = prepare_rows_with_durable_resume(session, **args)
        try:
            assert len(list(replay)) == 2
            assert reports == before_replay
        finally:
            replay.close()
    finally:
        prepared.close()
        source.close()
