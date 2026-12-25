"""Crash/retry coverage for reducing aggregation preparation and row cursors."""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session, col, select

import backend.modules.ontology.tabular_mapping as tabular_mapping
import backend.modules.ontology.tabular_mapping.materialization.core as materialization_core
import backend.modules.ontology.tabular_mapping.materialization.prepared_resume as prepared_resume
import backend.modules.ontology.tabular_mapping.materialization.rows as materialization_rows
from backend.models.knowledge.entities import Entity
from backend.models.tables.tabular_materialization_scratch import TabularMaterializationPreparedRow
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularMaterializationPreparationCursor,
    TabularMaterializationRunCursor,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.tabular_mapping.materialization import (
    time_series_shadow_store as shadow_store,
)
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    MaterializedRowBatchWriter,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _mapping,
    _seed_ontology,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = pytest.mark.integration


@pytest.fixture(autouse=True)
def _synthetic_rows_have_no_cache_source(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(MaterializedRowBatchWriter, "build_time_series_cache", lambda self: None)


class _WorkerKilled(RuntimeError):
    pass


class _KillBeforeSecondRowBatchCommit:
    def __init__(self, session: Session) -> None:
        self.session = session
        self.committed_row_batches = 0

    def __call__(self) -> None:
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


def _time_series_config() -> dict[str, Any]:
    return {
        "time_series_properties": [
            {
                "property": f"score_{shadow}",
                "timestamp_column": "observed_at",
                "value_column": "score",
                "value_type": "number",
                "shadow": shadow,
            }
            for shadow in ("latest", "first", "count", "mean", "sum", "min", "max")
        ]
    }


@pytest.mark.parametrize(
    ("aggregation", "extra_config", "expected_names", "corrupt_prepared_shadow"),
    [
        (
            "latest_per_identity",
            {"latest_recency_column": "observed_at"},
            {"Ada new", "Grace new", "Linus"},
            False,
        ),
        (
            "aggregate_per_identity",
            {},
            {"Ada old", "Grace old", "Linus"},
            False,
        ),
        (
            "time_series",
            _time_series_config(),
            {"Ada old", "Grace old", "Linus"},
            False,
        ),
        (
            "time_series",
            _time_series_config(),
            set(),
            True,
        ),
    ],
)
def test_reducing_mode_retry_reuses_preparation_and_skips_committed_prefix(
    db_session: Session,
    project: Any,
    monkeypatch: pytest.MonkeyPatch,
    aggregation: str,
    extra_config: dict[str, Any],
    expected_names: set[str],
    corrupt_prepared_shadow: bool,
) -> None:
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 2)
    entity_type = f"resume_{aggregation}"
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=[entity_type],
    )
    rows = [
        {"person_id": "p1", "name": "Ada old", "observed_at": "1", "score": "10"},
        {"person_id": "p2", "name": "Grace old", "observed_at": "1", "score": "20"},
        {"person_id": "p1", "name": "Ada new", "observed_at": "2", "score": "11"},
        {"person_id": "p3", "name": "Linus", "observed_at": "1", "score": "30"},
        {"person_id": "p2", "name": "Grace new", "observed_at": "2", "score": "21"},
    ]
    table = _datatable(
        db_session,
        project,
        name=f"Resume {aggregation}",
        columns=_columns("person_id", "name", "observed_at", "score"),
        pk_columns=["person_id"],
        row_count=len(rows),
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type=entity_type,
        identity_columns=["person_id"],
        name_column="name",
        property_mappings=(
            []
            if aggregation == "time_series"
            else [{"property": "score", "column": "score", "type": "number"}]
        ),
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "aggregation": aggregation,
        "property_provenance_mode": "row",
        **extra_config,
    }
    db_session.add(mapping)
    db_session.commit()
    monkeypatch.setattr(
        tabular_mapping,
        "open_row_stream",
        fake_arrow_open_row_stream_by_table({table.id: rows}),
    )

    preparations = 0
    original_prepare = prepared_resume.prepare_materialization_rows

    def count_preparation(*args: Any, **kwargs: Any) -> Any:
        nonlocal preparations
        preparations += 1
        return original_prepare(*args, **kwargs)

    monkeypatch.setattr(prepared_resume, "prepare_materialization_rows", count_preparation)
    shadow_builds = 0
    original_shadow_build = shadow_store.build_time_series_shadow_lookup

    def count_shadow_build(*args: Any, **kwargs: Any) -> Any:
        nonlocal shadow_builds
        shadow_builds += 1
        return original_shadow_build(*args, **kwargs)

    monkeypatch.setattr(shadow_store, "build_time_series_shadow_lookup", count_shadow_build)
    row_calls: list[int] = []
    original_materialize = materialization_rows._materialize_one_row

    def count_row(*args: Any, **kwargs: Any) -> None:
        row_calls.append(kwargs["row_index"])
        original_materialize(*args, **kwargs)

    monkeypatch.setattr(materialization_rows, "_materialize_one_row", count_row)

    with pytest.raises(_WorkerKilled):
        tabular_mapping.materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
            phase_checkpoint=_KillBeforeSecondRowBatchCommit(db_session),
        )
    db_session.rollback()
    run = db_session.scalars(
        select(TabularOntologyMaterializationRun).where(
            col(TabularOntologyMaterializationRun.mapping_id) == mapping.id
        )
    ).one()
    cursor = db_session.get(TabularMaterializationRunCursor, run.id)
    assert cursor is not None and cursor.rows_committed == 2
    first_attempt_calls = list(row_calls)
    assert first_attempt_calls == [0, 1, 2]

    if corrupt_prepared_shadow:
        preparation = db_session.get(TabularMaterializationPreparationCursor, run.id)
        assert preparation is not None
        prepared_row = db_session.get(
            TabularMaterializationPreparedRow,
            (run.id, preparation.generation, 2),
        )
        assert prepared_row is not None and prepared_row.payload is not None
        prepared_row.payload = {
            key: value
            for key, value in prepared_row.payload.items()
            if key != shadow_store.PREPARED_TIME_SERIES_SHADOWS
        }
        db_session.add(prepared_row)
        db_session.commit()
        with pytest.raises(RuntimeError, match="durable prepared time-series shadows are missing"):
            tabular_mapping.materialize_tabular_ontology_mapping(
                db_session,
                mapping=mapping,
                datatable=table,
                tenant_id=project.tenant_id,
                actor_id=project.owner_id,
                existing_run=run,
                phase_checkpoint=db_session.commit,
            )
        assert shadow_builds == 1
        return

    row_calls.clear()
    completed = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        existing_run=run,
        phase_checkpoint=db_session.commit,
    )
    db_session.commit()

    assert completed.status == "completed", completed.failures
    assert preparations == 1, "retry must reopen the published preparation ledger"
    assert shadow_builds == (1 if aggregation == "time_series" else 0)
    assert row_calls == [2], "retry must process only the uncommitted prepared suffix"
    assert completed.row_count == (len(rows) if aggregation == "aggregate_per_identity" else 3)
    entities = list(
        db_session.scalars(
            select(Entity).where(
                col(Entity.project_id) == project.id,
                col(Entity.entity_type) == entity_type,
            )
        )
    )
    assert {entity.canonical_name for entity in entities} == expected_names
    if aggregation == "time_series":
        shadows_by_identity = {
            entity.properties["_tabular"]["identity"]["person_id"]: {
                name: entity.properties[name]
                for name in (
                    "score_latest",
                    "score_first",
                    "score_count",
                    "score_mean",
                    "score_sum",
                    "score_min",
                    "score_max",
                )
            }
            for entity in entities
        }
        assert shadows_by_identity == {
            "p1": {
                "score_latest": "11",
                "score_first": "10",
                "score_count": 2,
                "score_mean": 10.5,
                "score_sum": 21.0,
                "score_min": 10.0,
                "score_max": 11.0,
            },
            "p2": {
                "score_latest": "21",
                "score_first": "20",
                "score_count": 2,
                "score_mean": 20.5,
                "score_sum": 41.0,
                "score_min": 20.0,
                "score_max": 21.0,
            },
            "p3": {
                "score_latest": "30",
                "score_first": "30",
                "score_count": 1,
                "score_mean": 30.0,
                "score_sum": 30.0,
                "score_min": 30.0,
                "score_max": 30.0,
            },
        }
    contributions = list(
        db_session.scalars(
            select(EntityTabularContribution).where(
                col(EntityTabularContribution.materialization_run_id) == run.id
            )
        )
    )
    assert len(contributions) == 3
    assert len({row.row_key for row in contributions}) == 3
    assert all(
        shadow_store.PREPARED_TIME_SERIES_SHADOWS not in row.source_columns for row in contributions
    )


def test_nonresumable_time_series_does_not_trust_raw_reserved_shadow_column(
    db_session: Session,
    project: Any,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    entity_type = "untrusted_time_series_shadow"
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=[entity_type],
    )
    rows = [
        {
            "person_id": "p1",
            "name": "Ada old",
            "observed_at": "1",
            "score": "10",
            shadow_store.PREPARED_TIME_SERIES_SHADOWS: {"injected_property": "owned"},
        },
        {
            "person_id": "p1",
            "name": "Ada new",
            "observed_at": "2",
            "score": "11",
            shadow_store.PREPARED_TIME_SERIES_SHADOWS: {"injected_property": "owned"},
        },
    ]
    table = _datatable(
        db_session,
        project,
        name="Untrusted time-series shadow",
        columns=_columns("person_id", "name", "observed_at", "score"),
        pk_columns=["person_id"],
        row_count=len(rows),
    )
    mapping = _mapping(
        db_session,
        table,
        entity_type=entity_type,
        identity_columns=["person_id"],
        name_column="name",
        property_mappings=[],
    )
    mapping.mapping_config = {
        **mapping.mapping_config,
        "aggregation": "time_series",
        "property_provenance_mode": "row",
        "time_series_properties": [_time_series_config()["time_series_properties"][0]],
    }
    db_session.add(mapping)
    db_session.commit()
    monkeypatch.setattr(
        tabular_mapping,
        "open_row_stream",
        fake_arrow_open_row_stream_by_table({table.id: rows}),
    )

    completed = tabular_mapping.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    db_session.commit()

    assert completed.status == "completed", completed.failures
    entity = db_session.scalars(
        select(Entity).where(
            col(Entity.project_id) == project.id,
            col(Entity.entity_type) == entity_type,
        )
    ).one()
    assert entity.properties["score_latest"] == "11"
    assert "injected_property" not in entity.properties
