"""A row_filter slices one table into sibling mappings onto the same entity."""

# ruff: noqa: F403,F405

from __future__ import annotations

from backend.models.tables.tabular_timeseries_sources import (
    EntityTimeSeriesPropertyDefinition,
    EntityTimeSeriesSourceRef,
)
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    MaterializedRowBatchWriter,
)
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403

pytestmark = pytest.mark.integration


def _line_config(side: str, prefix: str) -> dict:
    return {
        "entity_type": "basketball_team",
        "identity_columns": ["team_id"],
        "name_column": "team_name",
        "aggregation": "time_series",
        "row_filter": {"is_offense": side == "offense"},
        "property_mappings": [],
        "relationship_mappings": [],
        "time_series_properties": [
            {
                "property": f"{prefix}_points",
                "timestamp_column": "game_date",
                "value_column": "points",
                "value_type": "number",
            }
        ],
    }


def test_row_filter_splits_offense_and_defense_lines_onto_one_team(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(MaterializedRowBatchWriter, "build_time_series_cache", lambda self: None)
    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["basketball_team"],
    )
    table = _datatable(
        db_session,
        project,
        name="Team game lines",
        columns=[
            {"name": "team_id", "type": "TEXT"},
            {"name": "team_name", "type": "TEXT"},
            {"name": "game_date", "type": "DATE"},
            {"name": "is_offense", "type": "BOOLEAN"},
            {"name": "points", "type": "INTEGER"},
        ],
        pk_columns=["team_id", "game_date", "is_offense"],
        row_count=4,
    )
    rows = [
        {
            "team_id": "duke",
            "team_name": "Duke",
            "game_date": date(2025, 1, 4),
            "is_offense": True,
            "points": 80,
        },
        {
            "team_id": "duke",
            "team_name": "Duke",
            "game_date": date(2025, 1, 4),
            "is_offense": False,
            "points": 61,
        },
        {
            "team_id": "duke",
            "team_name": "Duke",
            "game_date": date(2025, 1, 9),
            "is_offense": True,
            "points": 75,
        },
        {
            "team_id": "duke",
            "team_name": "Duke",
            "game_date": date(2025, 1, 9),
            "is_offense": False,
            "points": 70,
        },
    ]
    _patch_rows(monkeypatch, {table.id: rows})

    offense = create_manual_tabular_mapping(
        db_session,
        datatable=table,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        mapping_config=_line_config("offense", "off"),
        title="offense",
        proposed_by="test",
    )
    defense = create_manual_tabular_mapping(
        db_session,
        datatable=table,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        mapping_config=_line_config("defense", "def"),
        title="defense",
        proposed_by="test",
    )
    db_session.commit()
    db_session.refresh(offense)
    assert offense.status == "active", (
        "a sibling with a different row_filter must not be superseded"
    )
    assert defense.status == "active"

    for mapping in (offense, defense):
        run = materialize_tabular_ontology_mapping(
            db_session,
            mapping=mapping,
            datatable=table,
            tenant_id=project.tenant_id,
            actor_id=project.owner_id,
        )
        db_session.commit()
        assert run.status == "completed", run.error
        assert run.entity_count == 1, (
            run.failed_row_count,
            run.error,
            run.rows_total,
            run.rows_processed,
            run.status,
        )

    teams = [entity for entity in _entities(db_session, project) if entity.archived_at is None]
    assert [entity.canonical_name for entity in teams] == ["Duke"]
    definitions = db_session.scalars(
        select(EntityTimeSeriesPropertyDefinition).where(
            col(EntityTimeSeriesPropertyDefinition.mapping_id).in_([offense.id, defense.id])
        )
    ).all()
    assert {definition.mapping_id: definition.property_name for definition in definitions} == {
        offense.id: "off_points",
        defense.id: "def_points",
    }
    refs = db_session.scalars(
        select(EntityTimeSeriesSourceRef).where(
            col(EntityTimeSeriesSourceRef.entity_id) == teams[0].id
        )
    ).all()
    assert {ref.mapping_id: ref.identity_filter for ref in refs} == {
        offense.id: {"team_id": "duke", "is_offense": True},
        defense.id: {"team_id": "duke", "is_offense": False},
    }
