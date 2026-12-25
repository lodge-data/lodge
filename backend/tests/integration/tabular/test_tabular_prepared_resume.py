"""PostgreSQL contracts for durable reducing-mode preparation reuse."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

import backend.modules.ontology.tabular_mapping.materialization.prepared_resume as resume_module
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.common import MappingValidation, schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.progress import StageTimings
from backend.modules.ontology.tabular_mapping.materialization.row_source import RowSource
from backend.modules.ontology.tabular_mapping.materialization.run_scratch import RunScratch
from backend.modules.ontology.tabular_mapping.materialization.time_series_shadow_store import (
    PREPARED_TIME_SERIES_SHADOWS,
)

pytestmark = pytest.mark.integration


def _records(
    session: Session,
    project: Project,
    aggregation: str,
) -> tuple[DataTable, TabularOntologyMapping, TabularOntologyMaterializationRun]:
    table = DataTable(
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name=f"Prepared resume {aggregation}",
        pg_table_name=f"prepared_resume_{uuid.uuid4().hex[:12]}",
        columns=[
            {"name": "identity", "type": "TEXT"},
            {"name": "recency", "type": "BIGINT"},
            {"name": "value", "type": "BIGINT"},
        ],
        row_count=3,
    )
    session.add(table)
    session.flush()
    mapping = TabularOntologyMapping(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        name=f"Prepared resume {aggregation}",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={"aggregation": aggregation, "identity_columns": ["identity"]},
    )
    session.add(mapping)
    session.flush()
    run = TabularOntologyMaterializationRun(
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        mapping_id=mapping.id,
        schema_fingerprint=mapping.schema_fingerprint,
        status="running",
    )
    session.add(run)
    session.commit()
    return table, mapping, run


@pytest.mark.parametrize(
    ("aggregation", "expected"),
    [
        (
            "latest_per_identity",
            [
                {"identity": "b", "recency": 2, "value": 30},
                {"identity": "a", "recency": 1, "value": 10},
            ],
        ),
        (
            "time_series",
            [
                {"identity": "b", "recency": 2, "value": 30},
                {"identity": "a", "recency": 1, "value": 10},
            ],
        ),
        (
            "aggregate_per_identity",
            [
                {"identity": "a", "recency": 2, "value": 30},
                {"identity": "b", "recency": 2, "value": 30},
            ],
        ),
    ],
)
def test_reducing_preparation_reopens_without_recomputing(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    aggregation: str,
    expected: list[dict[str, object]],
) -> None:
    table, mapping, run = _records(db_session, project, aggregation)
    source_rows_data = [
        {"identity": "a", "recency": 1, "value": 10},
        {"identity": "a", "recency": 2, "value": 20},
        {"identity": "b", "recency": 2, "value": 30},
    ]
    timings = StageTimings()
    source = RowSource.from_list(source_rows_data)
    source._stage_timings = timings
    source_take = source._take
    source_take_calls = 0

    def counted_take(positions):
        nonlocal source_take_calls
        source_take_calls += 1
        return source_take(positions)

    source._take = counted_take
    prepared = (
        RowSource.from_positions(source, [2, 0])
        if aggregation != "aggregate_per_identity"
        else RowSource.from_list(expected)
    )
    prepare_calls = 0

    def prepare_once(*_args: object, **_kwargs: object) -> RowSource:
        nonlocal prepare_calls
        prepare_calls += 1
        if prepare_calls > 1:
            raise AssertionError("published preparation was recomputed")
        return prepared

    monkeypatch.setattr(resume_module, "prepare_materialization_rows", prepare_once)
    progress: list[tuple[str, int | None, int | None]] = []
    scratch = RunScratch(
        db_session,
        run_id=run.id,
        project_id=project.id,
        tenant_id=project.tenant_id,
    )
    validation = MappingValidation(
        entity_type="prepared_resume",
        identity_columns=["identity"],
        name_column=None,
        property_mappings=[],
        relationship_mappings=[],
        aggregation=aggregation,
        time_series_properties=(
            [
                {
                    "property": "shadow_value",
                    "timestamp_column": "recency",
                    "value_column": "value",
                    "value_type": "number",
                    "shadow": "latest",
                }
            ]
            if aggregation == "time_series"
            else []
        ),
    )

    first = resume_module.prepare_rows_with_durable_resume(
        db_session,
        run=run,
        mapping=mapping,
        datatable=table,
        validation=validation,
        source_rows=source,
        scratch=scratch,
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=None,
        progress_callback=lambda stage, current, total: progress.append((stage, current, total)),
    )
    first_rows = list(first)
    assert [
        {key: value for key, value in row.items() if key != PREPARED_TIME_SERIES_SHADOWS}
        for row in first_rows
    ] == expected
    if aggregation == "time_series":
        assert [row[PREPARED_TIME_SERIES_SHADOWS] for row in first_rows] == [
            {"shadow_value": 30},
            {"shadow_value": 20},
        ]

    # Output semantics can change without invalidating immutable source preparation.
    from backend.modules.ontology.tabular_mapping.materialization import resume

    monkeypatch.setattr(resume, "OUTPUT_SCRATCH_CONTRACT", "changed-output-contract")

    reopened = resume_module.prepare_rows_with_durable_resume(
        db_session,
        run=run,
        mapping=mapping,
        datatable=table,
        validation=validation,
        source_rows=source,
        scratch=scratch,
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=None,
        progress_callback=lambda stage, current, total: progress.append((stage, current, total)),
    )

    reopened_rows = list(reopened)
    assert reopened_rows == first_rows
    assert list(reopened.iter_from(1)) == first_rows[1:]
    assert reopened.take_rows([1, 0, 1]) == [first_rows[1], first_rows[0], first_rows[1]]
    assert prepare_calls == 1
    assert source_take_calls == (1 if aggregation != "aggregate_per_identity" else 0)
    assert timings.item_counts["runtime.prepared_rows_resume_miss"] == len(expected)
    assert timings.item_counts["runtime.prepared_rows_resume_hit"] == len(expected)
    assert ("persisting_prepared_rows", len(expected), len(expected)) in progress
    assert ("reusing_prepared_rows", len(expected), len(expected)) in progress


def test_time_series_shadow_build_failure_closes_prepared_source(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    table, mapping, run = _records(db_session, project, "time_series")
    source = RowSource.from_list([{"identity": "a", "recency": 1, "value": 10}])
    closed = False

    def close_prepared() -> None:
        nonlocal closed
        closed = True

    prepared = RowSource(
        count=1,
        factory=lambda: iter([{"identity": "a", "recency": 1, "value": 10}]),
        close=close_prepared,
    )
    monkeypatch.setattr(
        resume_module,
        "prepare_materialization_rows",
        lambda *_args, **_kwargs: prepared,
    )

    def fail_shadow_build(**_kwargs: object) -> None:
        raise RuntimeError("shadow build failed")

    monkeypatch.setattr(
        resume_module.time_series_shadow_store,
        "build_recorded_time_series_shadow_lookup",
        fail_shadow_build,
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
                "property": "shadow_value",
                "timestamp_column": "recency",
                "value_column": "value",
                "value_type": "number",
                "shadow": "latest",
            }
        ],
    )

    with pytest.raises(RuntimeError, match="shadow build failed"):
        resume_module.prepare_rows_with_durable_resume(
            db_session,
            run=run,
            mapping=mapping,
            datatable=table,
            validation=validation,
            source_rows=source,
            scratch=RunScratch(
                db_session,
                run_id=run.id,
                project_id=project.id,
                tenant_id=project.tenant_id,
            ),
            phase_checkpoint=db_session.commit,
            deferred_terminal_state=None,
        )

    assert closed
