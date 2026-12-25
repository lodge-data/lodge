"""Opt-in production-shape benchmark for keyed roster materialization."""
from __future__ import annotations

import os
import time
import uuid

import pytest
from sqlalchemy import func
from sqlmodel import Session, select

import backend.modules.ontology.tabular_mapping as tabular_service
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.entity_type_definitions import EntityTypeDefinition
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.ontology_property_provenance import (
    OntologyPropertyProvenance,
)
from backend.models.knowledge.relationship_type_definitions import (
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    EntityTimeSeriesPropertyRef,
    TabularOntologyMapping,
)
from backend.modules.ontology.projection.async_runs import (
    MaterializationProgress,
    enqueue_materialization_run,
)
from backend.modules.ontology.tabular_mapping import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)
from backend.tests.integration.misc.roster_scale_helpers import (
    TEAM_COUNT as _TEAM_COUNT,
)
from backend.tests.integration.misc.roster_scale_helpers import (
    TIME_SERIES_PROPERTY_COUNT,
    assert_relationship_ledger_counts,
    claim_run,
    complete_claimed_run,
    roster_rows,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("LODGE_RUN_ROSTER_SCALE_TEST") != "1",
        reason="set LODGE_RUN_ROSTER_SCALE_TEST=1 for the 175,746-row benchmark",
    ),
]
def test_keyed_roster_materialization_at_production_shape(
    db_session: Session,
    session_factory,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rows = roster_rows()
    table = DataTable(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        display_name="Cleaned Coach Roster Rows - Team Keyed",
        pg_table_name=f"dt_{uuid.uuid4().hex}",
        columns=[
            {"name": "team_identity_key", "type": "TEXT"},
            {"name": "team_name", "type": "TEXT"},
            {"name": "roster_year", "type": "TEXT"},
            {"name": "coach", "type": "TEXT"},
            *[
                {"name": f"metric_{index:02d}", "type": "TEXT"}
                for index in range(TIME_SERIES_PROPERTY_COUNT)
            ],
        ],
        row_count=len(rows),
    )
    mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Cleaned Coach Roster Rows - Team Keyed → basketball_team",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "basketball_team",
            "identity_columns": ["team_identity_key"],
            "aggregation": "time_series",
            "name_column": "team_name",
            "property_mappings": [],
            "relationship_mappings": [],
            "time_series_properties": [
                {
                    "property": f"metric_{index:02d}_by_season",
                    "timestamp_column": "roster_year",
                    "value_column": f"metric_{index:02d}",
                    "value_type": "number",
                }
                for index in range(TIME_SERIES_PROPERTY_COUNT)
            ],
            "schema_fingerprint": schema_fingerprint(table),
        },
    )
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="basketball_team",
            display_name="Basketball team",
            properties=[],
        )
    )
    db_session.add(
        EntityTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="person",
            display_name="Person",
            properties=[],
        )
    )
    db_session.add(
        RelationshipTypeDefinition(
            tenant_id=project.tenant_id,
            project_id=project.id,
            name="coaches_team",
            display_name="Coaches team",
            from_entity_type="person",
            to_entity_type="basketball_team",
            cardinality="many_to_many",
            properties=[],
        )
    )
    db_session.add(table)
    db_session.add(mapping)
    db_session.commit()
    queued = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    run_id = queued.id
    db_session.commit()
    claimed, lease_token = claim_run(db_session, session_factory, run_id)

    monkeypatch.setattr(
        tabular_service,
        "open_row_stream",
        fake_arrow_open_row_stream_by_table({table.id: rows}, batch_size=5_000),
    )
    progress: list[tuple[str, int | None, int | None]] = []
    progress_writer = MaterializationProgress(
        session_factory, run_id=run_id, lease_token=lease_token
    )

    def report_progress(
        stage: str,
        rows_processed: int | None,
        rows_total: int | None,
    ) -> None:
        progress_writer.report(stage, rows_processed, rows_total)
        progress.append((stage, rows_processed, rows_total))

    started = time.perf_counter()
    terminal_state = MaterializationTerminalState()
    run = tabular_service.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        include_inferred_relationships=False,
        existing_run=claimed,
        progress_callback=report_progress,
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=terminal_state,
    )
    run = complete_claimed_run(db_session, run, lease_token, terminal_state)
    elapsed = time.perf_counter() - started

    projection = db_session.exec(
        select(OntologyProjectionRun)
        .where(OntologyProjectionRun.project_id == project.id)
        .order_by(OntologyProjectionRun.started_at.desc())
    ).first()
    assert projection is not None
    timings = (projection.metadata_json or {}).get("tabular_materialization_stage_timings_sec")
    print(
        {
            "source_rows": len(rows),
            "entities": run.entity_count,
            "elapsed_seconds": round(elapsed, 3),
            "stage_timings_sec": timings,
        }
    )
    assert run.status == "completed"
    assert run.row_count == _TEAM_COUNT
    assert run.entity_count == _TEAM_COUNT
    stages = [stage for stage, _processed, _total in progress]
    required_stages = [
        "reading_rows",
        "preparing_rows",
        "folding_time_series_values",
        "projecting_entities",
        "persisting_entities",
        "writing_time_series_refs",
        "materializing_profiles",
        "graph_ready_indexing_properties",
        "finalizing",
    ]
    assert [stages.index(stage) for stage in required_stages] == sorted(
        stages.index(stage) for stage in required_stages
    )
    assert "writing_property_provenance" not in stages
    assert "building_indexes" not in stages
    assert "scanning_source_rows" not in stages
    assert "syncing_property_values" not in stages
    time_series_progress = [
        processed for stage, processed, _total in progress if stage == "writing_time_series_refs"
    ]
    assert time_series_progress[0] == 0
    assert time_series_progress[-1] == _TEAM_COUNT
    assert time_series_progress == sorted(time_series_progress)
    assert elapsed < 15
    assert run.stage == "completed"
    assert run.rows_processed == _TEAM_COUNT
    assert run.rows_total == _TEAM_COUNT
    assert run.lease_token is None

    reuse_started = time.perf_counter()
    current = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    assert current.id == run.id
    assert current.status == "completed"
    assert time.perf_counter() - reuse_started < 1

    rerun_queued = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        force_rebuild=True,
    )
    rerun_id = rerun_queued.id
    db_session.commit()
    rerun_claimed, rerun_lease_token = claim_run(db_session, session_factory, rerun_id)
    rerun_started = time.perf_counter()
    rerun_terminal_state = MaterializationTerminalState()
    rerun = tabular_service.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        include_inferred_relationships=False,
        existing_run=rerun_claimed,
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=rerun_terminal_state,
    )
    rerun = complete_claimed_run(
        db_session,
        rerun,
        rerun_lease_token,
        rerun_terminal_state,
    )
    rerun_elapsed = time.perf_counter() - rerun_started
    print({"team_rerun_elapsed_seconds": round(rerun_elapsed, 3)})
    assert rerun.status == "completed"
    assert rerun.entity_count == _TEAM_COUNT
    assert rerun.failed_row_count == 0
    assert rerun_elapsed < 15
    ref_count = db_session.scalar(
        select(func.count())
        .select_from(EntityTimeSeriesPropertyRef)
        .where(EntityTimeSeriesPropertyRef.mapping_id == mapping.id)
    )
    assert ref_count == 4_071 * TIME_SERIES_PROPERTY_COUNT
    duplicated_provenance_count = db_session.scalar(
        select(func.count())
        .select_from(OntologyPropertyProvenance)
        .where(
            OntologyPropertyProvenance.mapping_id == mapping.id,
            OntologyPropertyProvenance.property_name.in_(
                [f"metric_{index:02d}_by_season" for index in range(TIME_SERIES_PROPERTY_COUNT)]
            ),
        )
    )
    assert duplicated_provenance_count == 0

    person_mapping = TabularOntologyMapping(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        project_id=project.id,
        datatable_id=table.id,
        version=2,
        status="active",
        name="Cleaned Coach Roster Rows - Team Keyed → person",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config={
            "entity_type": "person",
            "identity_columns": ["coach"],
            "aggregation": "latest_per_identity",
            "latest_recency_column": "roster_year",
            "name_column": "coach",
            "property_mappings": [],
            "relationship_mappings": [
                {
                    "relationship_type": "coaches_team",
                    "source_columns": ["coach"],
                    "target_mapping_id": str(mapping.id),
                    "target_identity_columns": ["team_identity_key"],
                    "target_entity_type": "basketball_team",
                    "join_table_id": str(table.id),
                    "join_source_columns": ["coach"],
                    "join_target_columns": ["team_identity_key"],
                    "valid_from_column": "roster_year",
                    "valid_to_column": "roster_year",
                }
            ],
            "schema_fingerprint": schema_fingerprint(table),
        },
    )
    db_session.add(person_mapping)
    db_session.commit()
    person_queued = enqueue_materialization_run(
        db_session,
        mapping=person_mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
    )
    person_run_id = person_queued.id
    db_session.commit()
    person_claimed, person_lease_token = claim_run(db_session, session_factory, person_run_id)
    person_progress: list[tuple[str, int | None, int | None]] = []
    person_progress_writer = MaterializationProgress(
        session_factory,
        run_id=person_run_id,
        lease_token=person_lease_token,
    )

    def report_person_progress(
        stage: str,
        rows_processed: int | None,
        rows_total: int | None,
    ) -> None:
        person_progress_writer.report(stage, rows_processed, rows_total)
        person_progress.append((stage, rows_processed, rows_total))

    person_started = time.perf_counter()
    person_terminal_state = MaterializationTerminalState()
    person_run = tabular_service.materialize_tabular_ontology_mapping(
        db_session,
        mapping=person_mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        include_inferred_relationships=False,
        existing_run=person_claimed,
        progress_callback=report_person_progress,
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=person_terminal_state,
    )
    person_run = complete_claimed_run(
        db_session,
        person_run,
        person_lease_token,
        person_terminal_state,
    )
    person_elapsed = time.perf_counter() - person_started
    expected_people = len({row["coach"] for row in rows})
    expected_relationships = len({(row["coach"], row["team_identity_key"]) for row in rows})
    person_projection = db_session.exec(
        select(OntologyProjectionRun)
        .where(OntologyProjectionRun.project_id == project.id)
        .order_by(OntologyProjectionRun.started_at.desc())
    ).first()
    assert person_projection is not None
    person_timings = (person_projection.metadata_json or {}).get(
        "tabular_materialization_stage_timings_sec"
    )
    print(
        {
            "person_source_rows": len(rows),
            "people": person_run.entity_count,
            "relationships": person_run.relationship_count,
            "elapsed_seconds": round(person_elapsed, 3),
            "stage_timings_sec": person_timings,
        }
    )
    assert person_run.status == "completed"
    assert person_run.entity_count == expected_people
    assert person_run.relationship_count == expected_relationships
    assert_relationship_ledger_counts(
        db_session,
        project_id=project.id,
        mapping_id=person_mapping.id,
        relationship_type="coaches_team",
        expected_relationships=expected_relationships,
        expected_compact_assertions=0,
    )
    assert person_progress[-1][0] == "finalizing"
    assert person_run.stage == "completed"
    assert person_run.lease_token is None

    dense_rerun_queued = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        force_rebuild=True,
    )
    dense_rerun_id = dense_rerun_queued.id
    db_session.commit()
    dense_rerun_claimed, dense_rerun_lease_token = claim_run(
        db_session, session_factory, dense_rerun_id
    )

    dense_rerun_started = time.perf_counter()
    dense_rerun_terminal_state = MaterializationTerminalState()
    dense_rerun = tabular_service.materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=None,
        include_inferred_relationships=False,
        existing_run=dense_rerun_claimed,
        phase_checkpoint=db_session.commit,
        deferred_terminal_state=dense_rerun_terminal_state,
    )
    dense_rerun = complete_claimed_run(
        db_session,
        dense_rerun,
        dense_rerun_lease_token,
        dense_rerun_terminal_state,
    )
    dense_rerun_elapsed = time.perf_counter() - dense_rerun_started
    dense_projection = db_session.exec(
        select(OntologyProjectionRun)
        .where(OntologyProjectionRun.project_id == project.id)
        .order_by(OntologyProjectionRun.started_at.desc())
    ).first()
    assert dense_projection is not None
    dense_timings = (dense_projection.metadata_json or {}).get(
        "tabular_materialization_stage_timings_sec"
    )
    print(
        {
            "dense_team_rerun_elapsed_seconds": round(dense_rerun_elapsed, 3),
            "stage_timings_sec": dense_timings,
        }
    )
    assert dense_rerun.status == "completed"
    assert dense_rerun.entity_count == _TEAM_COUNT
    assert dense_rerun.failed_row_count == 0
    assert dense_rerun_elapsed < 15
    assert dense_timings is not None
    assert set(dense_timings) >= {
        "entity_projection_columns",
        "stale_cleanup.flush_pending_changes",
        "stale_cleanup.archive_type_mismatches",
        "stale_cleanup.delete_contribution_rows",
        "stale_cleanup.purge_entity_properties",
        "time_series_property_refs",
    }
    latest_projection_entity_count = db_session.scalar(
        select(func.count())
        .select_from(Entity)
        .where(
            Entity.source_mapping_id == mapping.id,
            Entity.projection_run_id == dense_projection.id,
        )
    )
    assert latest_projection_entity_count == _TEAM_COUNT
