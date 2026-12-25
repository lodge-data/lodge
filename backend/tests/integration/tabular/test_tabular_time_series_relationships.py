"""Time-series mappings relate every observation, not one representative row."""

from __future__ import annotations

import importlib
from datetime import datetime, timezone
from typing import Any

import pytest
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import text
from sqlalchemy.engine import Engine
from sqlmodel import Session

import backend.modules.ontology.tabular_mapping as tabular_mapping_service
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.modules.ontology.tabular_mapping.common import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization import core as materialization_core
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    MaterializedRowBatchWriter,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table


@pytest.fixture(autouse=True)
def _synthetic_sources_skip_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    # These relationship cases supply row streams without a committed source transaction.
    monkeypatch.setattr(MaterializedRowBatchWriter, "build_time_series_cache", lambda self: None)


@pytest.fixture(scope="module", autouse=True)
def _install_native_sql_helpers(owner_engine: Engine) -> None:
    """Install production SQL functions absent from metadata-created test databases."""
    with owner_engine.connect() as connection:
        operations = Operations(MigrationContext.configure(connection))
        for name in (
            "0529_canonical_jsonb_fingerprint",
            "0530_profile_source_digest",
            "0533_profile_timestamp_precision",
        ):
            migration = importlib.import_module(f"backend.migrations.versions.{name}")
            original_operations = migration.op
            try:
                migration.op = operations
                migration.upgrade()
            finally:
                migration.op = original_operations
        connection.commit()


def _games_table(session: Session, project: Project):
    return _datatable(  # noqa: F405
        session,
        project,
        name="Games",
        columns=[{"name": "game_id", "type": "TEXT"}, {"name": "label", "type": "TEXT"}],
        pk_columns=["game_id"],
        row_count=3,
    )


def _box_table(session: Session, project: Project):
    return _datatable(  # noqa: F405
        session,
        project,
        name="Player Box",
        columns=[
            {"name": "player_id", "type": "TEXT"},
            {"name": "game_id", "type": "TEXT"},
            {"name": "game_date", "type": "TEXT"},
            {"name": "points", "type": "NUMERIC"},
        ],
        pk_columns=["player_id", "game_id"],
        row_count=5,
    )


def _time_series_box_mapping(
    session: Session, table, games_mapping, *, valid_to_column: str | None = "game_date"
) -> Any:
    from backend.models.tables.tabular_ontology import TabularOntologyMapping

    config: dict[str, Any] = {
        "entity_type": "person",
        "display_name": "Person",
        "identity_columns": ["player_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": [
            {
                "relationship_type": "person_appeared_in_game",
                "source_columns": ["game_id"],
                "target_mapping_id": str(games_mapping.id),
                "target_identity_columns": ["game_id"],
                "valid_from_column": "game_date",
                "valid_to_column": valid_to_column,
            }
        ],
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": "time_series",
        "time_series_properties": [
            {
                "property": "points",
                "timestamp_column": "game_date",
                "value_column": "points",
                "value_type": "number",
            }
        ],
    }
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Player Box mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


@pytest.mark.parametrize("ledger_mode", ["legacy", "bundled"])
def test_time_series_rows_relate_every_observation_dated_by_its_timestamp(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    ledger_mode: str,
) -> None:
    """One player, three games: three dated game edges, one entity.

    Bundled mode takes the compiled path; legacy takes the per-row path.
    """

    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode)
    # Five source rows over three drain batches: the player's edges must merge
    # across batches - bundled must not replace them with the last batch's
    # bundle, and per-row must widen the edge an earlier batch already wrote.
    monkeypatch.setattr(materialization_core, "DEFAULT_ROW_WRITE_BATCH_SIZE", 2)
    _seed_ontology(  # noqa: F405
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["person", "game"],
        relationship_types=[("person_appeared_in_game", "person", "game")],
    )
    games = _games_table(db_session, project)
    box = _box_table(db_session, project)
    box_rows = [
        {"player_id": "p1", "game_id": "g1", "game_date": "2026-01-05", "points": "10"},
        {"player_id": "p1", "game_id": "g2", "game_date": "2026-01-09", "points": "12"},
        {"player_id": "p1", "game_id": "g3", "game_date": "2026-01-14", "points": "8"},
        # A repeated observation of g1 later on widens that edge.
        {"player_id": "p1", "game_id": "g1", "game_date": "2026-02-01", "points": "9"},
        # A blank explicit interval keeps its edge without erasing prior dates.
        {"player_id": "p1", "game_id": "g2", "game_date": "", "points": "0"},
    ]
    rows_by_table = {
        games.id: [
            {"game_id": "g1", "label": "Game 1"},
            {"game_id": "g2", "label": "Game 2"},
            {"game_id": "g3", "label": "Game 3"},
        ],
        box.id: box_rows,
    }
    if ledger_mode == "bundled":
        monkeypatch.setattr(
            tabular_mapping_service,
            "open_row_stream",
            fake_arrow_open_row_stream_by_table(rows_by_table),
        )
    else:
        _patch_rows(monkeypatch, rows_by_table)  # noqa: F405
    games_mapping = _mapping(  # noqa: F405
        db_session, games, entity_type="game", identity_columns=["game_id"], name_column="label"
    )
    games_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=games_mapping,
        datatable=games,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert games_run.status == "completed", games_run.failures

    mapping = _time_series_box_mapping(db_session, box, games_mapping)
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=box,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.status == "completed", run.failures
    assert run.entity_count == 1, "one person entity, not one per game"

    # The edges view unions physical edges with bundled observations.
    edges = db_session.execute(
        text(
            "SELECT to_entity_id, valid_from, valid_to FROM ontology_relationship_edges "
            "WHERE project_id = :project_id "
            "AND relationship_type = 'person_appeared_in_game'"
        ),
        {"project_id": project.id},
    ).all()
    assert len(edges) == 3, "every observed game is a relationship of the player"
    by_target = {edge.to_entity_id: (edge.valid_from, edge.valid_to) for edge in edges}
    intervals = sorted(by_target.values(), key=lambda pair: pair[0])
    # g1: observed twice, widened across both dates.
    assert intervals[0][0] == datetime(2026, 1, 5, tzinfo=timezone.utc)
    assert intervals[0][1].date().isoformat() == "2026-02-01"
    # g2: dated on 01-09; the blank observation neither fails the row nor undates it.
    assert intervals[1][0] == datetime(2026, 1, 9, tzinfo=timezone.utc)
    assert intervals[1][1].date().isoformat() == "2026-01-09"
    assert intervals[2][0] == datetime(2026, 1, 14, tzinfo=timezone.utc)
    assert run.failed_row_count == 0, run.failures

    if ledger_mode != "bundled":
        return

    timing_payload = (run.execution_options or {}).get("stage_timings", {})
    timings = timing_payload.get("seconds", {})
    assert "runtime.relationship_source_spool_native" in timings
    assert "runtime.relationship_compile_native" in timings
    assert "runtime.relationship_target_dimension" in timings
    assert "runtime.relationship_native_ineligible.join_table" not in timings
    assert (
        timing_payload["db_calls"]["runtime.relationship_target_dimension_resolver_and_stream"] == 1
    )
    assert timing_payload["items"]["runtime.relationship_target_dimension.requested_distinct"] == 3
    assert timing_payload["items"]["runtime.relationship_target_dimension.resolved"] == 3
    assert timing_payload["items"]["runtime.relationship_target_dimension.missing"] == 0

    def bundle_state() -> tuple[Any, ...] | None:
        row = db_session.execute(
            text(
                "SELECT ctid::text, created_at, updated_at, relationship_ids, "
                "target_entity_ids, evidence_ids, mapping_ordinals, "
                "valid_from_values, valid_to_values, projection_run_id, "
                "relationship_projection_run_id "
                "FROM tabular_relationship_bundles WHERE mapping_id = :mapping_id"
            ),
            {"mapping_id": mapping.id},
        ).one_or_none()
        return tuple(row) if row is not None else None

    first_state = bundle_state()
    assert first_state is not None
    unchanged = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=box,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert unchanged.status == "completed", unchanged.failures
    unchanged_state = bundle_state()
    assert unchanged_state is not None
    assert unchanged_state[1] == first_state[1]
    assert unchanged_state[3:9] == first_state[3:9]
    current_projection_id = db_session.execute(
        text(
            "SELECT id FROM ontology_projection_runs "
            "WHERE metadata_json->>'tabular_materialization_run_id'=:run_id"
        ),
        {"run_id": str(unchanged.id)},
    ).scalar_one()
    assert unchanged_state[9:] == (current_projection_id, current_projection_id)

    # Remove g3 while retaining repeated p1 rows across all three drains. The
    # complete final observation set replaces the stale member exactly once.
    box_rows[2]["game_id"] = "g2"
    changed = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=box,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert changed.status == "completed", changed.failures
    changed_state = bundle_state()
    assert changed_state is not None and changed_state != first_state
    assert len(changed_state[3]) == 2

    # An active entity whose new rows produce no relationship observation must
    # lose its old bundle; active-row stale cleanup cannot preserve it.
    for row in box_rows:
        row["game_id"] = None
    emptied = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=box,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert emptied.status == "completed", emptied.failures
    assert bundle_state() is None


def test_bundled_native_open_end_relationship_emits_bundle_and_evidence(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A valid-from-only mapping must not lose every native relationship row."""

    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled")
    _seed_ontology(  # noqa: F405
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["person", "game"],
        relationship_types=[("person_appeared_in_game", "person", "game")],
    )
    games = _games_table(db_session, project)
    box = _box_table(db_session, project)
    game_rows = [{"game_id": "g1", "label": "Game 1"}]
    box_rows = [{"player_id": "p1", "game_id": "g1", "game_date": "2026-01-05", "points": "10"}]
    monkeypatch.setattr(
        tabular_mapping_service,
        "open_row_stream",
        fake_arrow_open_row_stream_by_table({games.id: game_rows, box.id: box_rows}),
    )
    games_mapping = _mapping(  # noqa: F405
        db_session, games, entity_type="game", identity_columns=["game_id"], name_column="label"
    )
    games_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=games_mapping,
        datatable=games,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert games_run.status == "completed", games_run.failures

    mapping = _time_series_box_mapping(db_session, box, games_mapping, valid_to_column=None)
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=mapping,
        datatable=box,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.status == "completed", run.failures
    timing_payload = (run.execution_options or {}).get("stage_timings", {})
    assert "runtime.relationship_compile_native" in timing_payload.get("seconds", {})
    assert timing_payload["items"]["runtime.relationship_native_observations"] == 1
    assert timing_payload["items"]["runtime.relationship_native_bundle_rows"] == 1
    bundle = db_session.execute(
        text(
            "SELECT relationship_ids, evidence_ids, valid_from_values, valid_to_values "
            "FROM tabular_relationship_bundles WHERE mapping_id = :mapping_id"
        ),
        {"mapping_id": mapping.id},
    ).one()
    assert len(bundle.relationship_ids) == 1
    assert len(bundle.evidence_ids) == 1
    assert bundle.valid_from_values == [datetime(2026, 1, 5, tzinfo=timezone.utc)]
    assert bundle.valid_to_values == [None]
