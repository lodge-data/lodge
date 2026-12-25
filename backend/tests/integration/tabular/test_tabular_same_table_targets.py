"""A second mapping on the same table is an ordinary direct target."""

from __future__ import annotations

import pytest
from sqlalchemy import func
from sqlmodel import Session, col, select

from backend.models.knowledge.entities import Entity
from backend.models.knowledge.tabular_relationship_bundles import TabularRelationshipBundle
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403


@pytest.mark.parametrize("ledger_mode", ["legacy", "bundled"])
def test_venues_derived_from_the_games_table_resolve_as_direct_targets(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, ledger_mode: str
) -> None:
    """Games -> venue edges where the venue mapping reads the games table too.

    Only a mapping's own entities are self-referential; another mapping on
    the same table already has its entities, so the compiled path may use it
    (bundled mode) and the per-row path must not defer it.
    """

    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode)
    _seed_ontology(  # noqa: F405
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["game", "venue"],
        relationship_types=[("game_at_venue", "game", "venue")],
    )
    games = _datatable(  # noqa: F405
        db_session,
        project,
        name="Games",
        columns=[
            {"name": "game_id", "type": "TEXT"},
            {"name": "venue_id", "type": "TEXT"},
            {"name": "venue_name", "type": "TEXT"},
        ],
        pk_columns=["game_id"],
        row_count=3,
    )
    _patch_rows(  # noqa: F405
        monkeypatch,
        {
            games.id: [
                {"game_id": "g1", "venue_id": "v1", "venue_name": "Arena"},
                {"game_id": "g2", "venue_id": "v1", "venue_name": "Arena"},
                {"game_id": "g3", "venue_id": "v2", "venue_name": "Dome"},
            ]
        },
    )
    venues_mapping = _mapping(  # noqa: F405
        db_session,
        games,
        entity_type="venue",
        identity_columns=["venue_id"],
        name_column="venue_name",
        property_mappings=[{"column": "venue_name", "property": "venue_name"}],
    )
    # One venue per identity: the games table repeats a venue per game.
    venues_mapping.mapping_config = {
        **dict(venues_mapping.mapping_config or {}),
        "aggregation": "latest_per_identity",
        "latest_recency_column": "game_id",
    }
    db_session.add(venues_mapping)
    db_session.commit()
    db_session.refresh(venues_mapping)
    venues_run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=venues_mapping,
        datatable=games,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert venues_run.status == "completed", venues_run.failures
    venue_entities = db_session.scalar(
        select(func.count())
        .select_from(Entity)
        .where(col(Entity.project_id) == project.id, col(Entity.entity_type) == "venue")
        .where(col(Entity.archived_at).is_(None))
    )
    assert venue_entities == 2

    games_mapping = _mapping(  # noqa: F405
        db_session,
        games,
        entity_type="game",
        identity_columns=["game_id"],
        name_column="game_id",
        version=2,
        relationship_mappings=[
            {
                "relationship_type": "game_at_venue",
                "source_columns": ["venue_id"],
                "target_mapping_id": str(venues_mapping.id),
                "target_identity_columns": ["venue_id"],
            }
        ],
    )
    # Row provenance is what the compiled path requires (and what production
    # mappings use); the assertion on bundles below proves the path taken.
    games_mapping.mapping_config = {
        **dict(games_mapping.mapping_config or {}),
        "property_provenance_mode": "row",
    }
    db_session.add(games_mapping)
    db_session.commit()
    db_session.refresh(games_mapping)
    run = materialize_tabular_ontology_mapping(
        db_session,
        mapping=games_mapping,
        datatable=games,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    assert run.status == "completed", run.failures
    assert run.entity_count == 3
    assert run.relationship_count == 3, "every game relates to its venue"
    bundles = db_session.scalar(
        select(func.count())
        .select_from(TabularRelationshipBundle)
        .where(col(TabularRelationshipBundle.mapping_id) == games_mapping.id)
    )
    # Bundled mode proves the compiled path took the same-table target.
    assert bundles == (3 if ledger_mode == "bundled" else 0)
