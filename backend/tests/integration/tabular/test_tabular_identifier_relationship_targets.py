"""A relationship may find its targets by identifier claim instead of by one mapping's rows.

The roster case: rosters name teams by an analytics team id. The teams exist,
created by an all-history teams table that writes that id as an entity-unique
claim, while the roster mapping never names that table. Linking by the claim
reaches them; a value no live team holds, or that several hold, stays unresolved
with a reason, and nothing is created.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlmodel import Session, col, select

from backend.models.base import utcnow
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.knowledge.identity_resolution import EntityIdentifierClaim, IdentityNamespace
from backend.models.knowledge.ontology_projections import OntologyProjectionRun
from backend.models.knowledge.relationship_type_definitions import (
    ENTITY_TYPE_WILDCARD,
    RelationshipTypeDefinition,
)
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.resolution.manual_merge_batch import merge_entity_batch
from backend.modules.ontology.tabular_mapping.materialization.target_mapping_lookup import (
    resolved_mapping_dependency_ids,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    MappingValidationError,
    _columns,
    _datatable,
    _patch_rows,
    _proposal,
    _seed_ontology,
    approve_tabular_ontology_proposal,
    materialize_tabular_ontology_mapping,
    schema_fingerprint,
)
from backend.tests.support.database_roles import system_scope

pytestmark = pytest.mark.integration

NAMESPACE = "court_metrics_team_id"


def approve(session: Session, project: Project, table, config: dict[str, Any]):
    return approve_tabular_ontology_proposal(
        session,
        proposal=_proposal(session, table, config),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


def run(session: Session, project: Project, mapping, table):
    return materialize_tabular_ontology_mapping(
        session,
        mapping=session.get(TabularOntologyMapping, mapping.id),
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )


def team_config(table) -> dict[str, Any]:
    """All-history teams, written with the analytics id as an entity-unique claim."""

    return {
        "entity_type": "team",
        "display_name": "All teams",
        "identity_columns": ["team_key"],
        "name_column": "team_name",
        "property_mappings": [{"property": "hoops_id", "column": "hoops_id", "type": "string"}],
        "relationship_mappings": [],
        "identity_resolution": {
            "identifier_claims": [
                {"namespace": NAMESPACE, "column": "hoops_id", "role": "entity_unique"}
            ]
        },
        "schema_fingerprint": schema_fingerprint(table),
    }


def roster_relationship(**extra: Any) -> dict[str, Any]:
    return {
        "relationship_type": "played_for",
        "source_columns": ["teamid"],
        "target_entity_type": "team",
        "target_identifier_namespace": NAMESPACE,
        **extra,
    }


def roster_config(table, *relationships: dict[str, Any], **extra: Any) -> dict[str, Any]:
    return {
        "entity_type": "player",
        "display_name": "Rosters",
        "identity_columns": ["player_id"],
        "name_column": "player_name",
        "property_mappings": [],
        "relationship_mappings": list(relationships) or [roster_relationship()],
        "schema_fingerprint": schema_fingerprint(table),
        **extra,
    }


def add_namespace(session: Session, project: Project) -> IdentityNamespace:
    namespace = IdentityNamespace(
        tenant_id=project.tenant_id, name=NAMESPACE, display_name="Court Metrics team ID"
    )
    session.add(namespace)
    session.commit()
    return namespace


def add_claimed_team(
    session: Session,
    project: Project,
    namespace: IdentityNamespace,
    *,
    name: str,
    value: str,
    archived: bool = False,
) -> Entity:
    """A team that holds ``value`` without any mapping having written it."""

    team = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="team",
        canonical_name=name,
        archived_at=utcnow() if archived else None,
    )
    session.add(team)
    session.flush()
    session.add(
        EntityIdentifierClaim(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_id=team.id,
            entity_type_name="team",
            namespace_id=namespace.id,
            namespace_name=NAMESPACE,
            raw_value=value,
            normalized_value=value,
            validation_status="valid",
        )
    )
    session.commit()
    return team


@pytest.fixture
def league(db_session: Session, project: Project, monkeypatch):
    """Teams from an all-history table, two hand-made duplicates and an archived team."""

    _seed_ontology(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["team", "player"],
        relationship_types=[("played_for", "player", "team")],
        cardinalities={"played_for": "many_to_many"},
    )
    namespace = add_namespace(db_session, project)
    teams = _datatable(
        db_session,
        project,
        name="All teams",
        columns=_columns("team_key", "team_name", "hoops_id"),
        pk_columns=["team_key"],
        row_count=2,
    )
    rosters = _datatable(
        db_session,
        project,
        name="Rosters 2026-27",
        columns=_columns("player_id", "player_name", "teamid"),
        pk_columns=["player_id"],
        row_count=6,
    )
    rows = {
        teams.id: [
            {"team_key": "wis-1898", "team_name": "Badgers", "hoops_id": "100"},
            {"team_key": "min-1895", "team_name": "Gophers", "hoops_id": "200"},
        ],
        rosters.id: [
            {"player_id": "p1", "player_name": "Ana", "teamid": "100"},
            {"player_id": "p2", "player_name": "Ben", "teamid": "200"},
            {"player_id": "p3", "player_name": "Cal", "teamid": "999"},
            {"player_id": "p4", "player_name": "Dee", "teamid": "300"},
            {"player_id": "p5", "player_name": "Eve", "teamid": "400"},
            {"player_id": "p6", "player_name": "Fay", "teamid": ""},
        ],
    }
    _patch_rows(monkeypatch, rows)
    team_mapping = approve(db_session, project, teams, team_config(teams))
    assert run(db_session, project, team_mapping, teams).status == "completed"
    add_claimed_team(db_session, project, namespace, name="Twin A", value="300")
    add_claimed_team(db_session, project, namespace, name="Twin B", value="300")
    add_claimed_team(db_session, project, namespace, name="Retired", value="400", archived=True)
    return namespace, teams, rosters, team_mapping, rows


def links(session: Session) -> set[tuple[str, str]]:
    session.expire_all()
    names = {entity.id: entity.canonical_name for entity in session.scalars(select(Entity))}
    return {
        (names[edge.from_entity_id], names[edge.to_entity_id])
        for edge in session.scalars(
            select(EntityRelationship).where(
                col(EntityRelationship.relationship_type) == "played_for"
            )
        )
    }


def team_count(session: Session) -> int:
    return len(list(session.scalars(select(Entity).where(col(Entity.entity_type) == "team"))))


def samples(session: Session, project: Project) -> list[dict]:
    stage = (
        session.scalars(
            select(OntologyProjectionRun)
            .where(col(OntologyProjectionRun.project_id) == project.id)
            .order_by(col(OntologyProjectionRun.started_at).desc())
            .limit(1)
        )
        .one()
        .stage_statuses["deterministic_relationship_projection"]
    )
    return stage["details"]["unresolved_target_samples"]


def test_rosters_link_to_teams_another_mapping_created_and_report_why_others_do_not(
    db_session: Session, project: Project, league
) -> None:
    _namespace, _teams, rosters, _team_mapping, _rows = league
    mapping = approve(db_session, project, rosters, roster_config(rosters))
    teams_before = team_count(db_session)

    result = run(db_session, project, mapping, rosters)

    assert result.status == "completed", result.failures
    assert links(db_session) == {("Ana", "Badgers"), ("Ben", "Gophers")}
    # 999: nobody holds it. 300: two live teams do. 400: only an archived team
    # does. Fay's blank cell names no target at all.
    assert result.unresolved_target_count == 3
    assert {
        (sample["target_identity"][NAMESPACE], sample["reason"])
        for sample in samples(db_session, project)
    } == {
        ("999", f"no live team holds this {NAMESPACE}"),
        ("300", f"ambiguous: 2 live team records hold this {NAMESPACE}"),
        ("400", f"no live team holds this {NAMESPACE}"),
    }
    assert team_count(db_session) == teams_before, "a target is never created"


def test_a_rerun_keeps_the_links_it_already_wrote(
    db_session: Session, project: Project, league
) -> None:
    _namespace, _teams, rosters, _team_mapping, _rows = league
    mapping = approve(db_session, project, rosters, roster_config(rosters))
    assert run(db_session, project, mapping, rosters).status == "completed"
    first = {edge.id for edge in db_session.scalars(select(EntityRelationship))}

    again = run(db_session, project, mapping, rosters)

    assert again.status == "completed", again.failures
    db_session.expire_all()
    assert {edge.id for edge in db_session.scalars(select(EntityRelationship))} == first
    assert links(db_session) == {("Ana", "Badgers"), ("Ben", "Gophers")}


def test_a_merged_away_holder_links_to_its_survivor(
    db_session: Session, project: Project, league
) -> None:
    namespace, _teams, rosters, _team_mapping, _rows = league
    badgers = db_session.scalars(
        select(Entity).where(col(Entity.canonical_name) == "Badgers")
    ).one()
    keeper = add_claimed_team(db_session, project, namespace, name="UW Badgers", value="77")
    with system_scope(db_session):
        merge_entity_batch(
            db_session,
            project_id=project.id,
            tenant_id=project.tenant_id,
            keeper_entity_id=keeper.id,
            duplicate_entity_ids=[badgers.id],
            actor_id=None,
            canonical_name=None,
            note="same team",
        )
    db_session.commit()
    mapping = approve(db_session, project, rosters, roster_config(rosters))

    result = run(db_session, project, mapping, rosters)

    assert result.status == "completed", result.failures
    assert ("Ana", "UW Badgers") in links(db_session)


@pytest.mark.parametrize("aggregation", ["time_series", "aggregate_per_identity"])
def test_a_multi_row_mapping_links_every_source_row_by_identifier(
    db_session: Session, project: Project, league, monkeypatch, aggregation: str
) -> None:
    _namespace, teams, _rosters, _team_mapping, rows = league
    # The row-stream fixture has no persisted parquet transaction for cache building.
    monkeypatch.setattr(
        "backend.modules.ontology.tabular_mapping.materialization.batching._build_time_series_cache",
        lambda _writer: None,
    )
    seasons = _datatable(
        db_session,
        project,
        name="Season lines",
        columns=_columns("player_id", "player_name", "season", "points", "teamid"),
        pk_columns=["player_id", "season"],
        row_count=3,
    )
    _patch_rows(
        monkeypatch,
        {
            **rows,
            seasons.id: [
                {
                    "player_id": "p1",
                    "player_name": "Ana",
                    "season": "2024-11-01",
                    "points": "9",
                    "teamid": "100",
                },
                {
                    "player_id": "p1",
                    "player_name": "Ana",
                    "season": "2025-11-01",
                    "points": "12",
                    "teamid": "200",
                },
                {
                    "player_id": "p2",
                    "player_name": "Ben",
                    "season": "2025-11-01",
                    "points": "4",
                    "teamid": "300",
                },
            ],
        },
    )
    config = roster_config(seasons)
    config["aggregation"] = aggregation
    if aggregation == "time_series":
        config["time_series_properties"] = [
            {
                "property": "points",
                "timestamp_column": "season",
                "value_column": "points",
                "value_type": "number",
            }
        ]
    mapping = approve(db_session, project, seasons, config)

    result = run(db_session, project, mapping, seasons)

    assert result.status == "completed", result.failures
    assert links(db_session) == {("Ana", "Badgers"), ("Ana", "Gophers")}
    assert result.unresolved_target_count == 1


def test_saving_refuses_entries_that_cannot_resolve_by_identifier(
    db_session: Session, project: Project, league
) -> None:
    _namespace, _teams, rosters, team_mapping, _rows = league
    refusals = {
        "unregistered": (roster_relationship(target_identifier_namespace="nope_id"), "registered"),
        "no type": (roster_relationship(target_entity_type=None), "target_entity_type"),
        "wrong type": (roster_relationship(target_entity_type="player"), "links to 'team'"),
        "two columns": (roster_relationship(source_columns=["teamid", "player_id"]), "exactly one"),
        "mixed": (
            roster_relationship(target_mapping_id=str(team_mapping.id)),
            "either one mapping's rows or an identifier",
        ),
        "placeholder": (
            roster_relationship(unresolved_target_policy={"mode": "scoped_entity"}),
            "never created",
        ),
    }
    for label, (relationship, message) in refusals.items():
        with pytest.raises(MappingValidationError, match=message):
            approve(db_session, project, rosters, roster_config(rosters, relationship))
        db_session.rollback()
        assert label


def test_a_link_kind_that_accepts_any_kind_takes_the_entry(
    db_session: Session, project: Project, league
) -> None:
    _namespace, _teams, rosters, _team_mapping, _rows = league
    db_session.execute(
        RelationshipTypeDefinition.__table__.update()
        .where(col(RelationshipTypeDefinition.name) == "played_for")
        .values(to_entity_type=ENTITY_TYPE_WILDCARD)
    )
    db_session.commit()

    mapping = approve(db_session, project, rosters, roster_config(rosters))

    assert mapping.mapping_config["relationship_mappings"][0]["target_entity_type"] == "team"


def test_saving_refuses_a_namespace_nobody_declared_unique_for_the_type(
    db_session: Session, project: Project, league
) -> None:
    _namespace, _teams, rosters, _team_mapping, _rows = league
    db_session.add(
        IdentityNamespace(tenant_id=project.tenant_id, name="loose_team_code", display_name="x")
    )
    db_session.commit()

    with pytest.raises(MappingValidationError, match="not declared unique"):
        approve(
            db_session,
            project,
            rosters,
            roster_config(
                rosters, roster_relationship(target_identifier_namespace="loose_team_code")
            ),
        )


def test_the_entry_names_the_registered_namespace_and_depends_on_the_claim_writers(
    db_session: Session, project: Project, league
) -> None:
    _namespace, _teams, rosters, team_mapping, _rows = league
    with pytest.raises(MappingValidationError, match="the registered name"):
        approve(
            db_session,
            project,
            rosters,
            roster_config(
                rosters, roster_relationship(target_identifier_namespace="Court-Metrics-Team-ID")
            ),
        )
    db_session.rollback()

    mapping = approve(
        db_session,
        project,
        rosters,
        roster_config(rosters, roster_relationship(target_project_id=str(project.id))),
    )

    dependencies = resolved_mapping_dependency_ids(
        db_session, mapping=mapping, project_branch_id=None
    )
    assert dependencies == [team_mapping.id]


def players(session: Session) -> set[str]:
    session.expire_all()
    return {
        entity.canonical_name
        for entity in session.scalars(
            select(Entity).where(
                col(Entity.entity_type) == "player", col(Entity.archived_at).is_(None)
            )
        )
    }


def test_a_row_that_requires_a_target_becomes_a_record_only_when_one_is_linked(
    db_session: Session, project: Project, league
) -> None:
    _namespace, _teams, rosters, _team_mapping, _rows = league
    mapping = approve(
        db_session,
        project,
        rosters,
        roster_config(rosters, roster_relationship(row_requires_target=True)),
    )

    result = run(db_session, project, mapping, rosters)

    assert result.status == "completed", result.failures
    # Cal (nobody holds 999), Dee (two teams hold 300), Eve (only an archived
    # team holds 400) and Fay (blank) name no known team, so they are no record.
    assert players(db_session) == {"Ana", "Ben"}
    assert links(db_session) == {("Ana", "Badgers"), ("Ben", "Gophers")}


def test_a_required_target_is_satisfied_by_any_flagged_entry(
    db_session: Session, project: Project, league
) -> None:
    namespace, _teams, rosters, _team_mapping, _rows = league
    add_claimed_team(db_session, project, namespace, name="Hawkeyes", value="p3")
    by_team = roster_relationship(row_requires_target=True)
    by_player_id = roster_relationship(source_columns=["player_id"], row_requires_target=True)
    mapping = approve(db_session, project, rosters, roster_config(rosters, by_team, by_player_id))

    result = run(db_session, project, mapping, rosters)

    assert result.status == "completed", result.failures
    # Cal's team value resolves to nothing, but his player id is held by a team.
    assert players(db_session) == {"Ana", "Ben", "Cal"}


def test_a_record_whose_row_no_longer_links_a_required_target_is_retired(
    db_session: Session, project: Project, league
) -> None:
    _namespace, _teams, rosters, _team_mapping, rows = league
    mapping = approve(
        db_session,
        project,
        rosters,
        roster_config(rosters, roster_relationship(row_requires_target=True)),
    )
    assert run(db_session, project, mapping, rosters).status == "completed"
    assert players(db_session) == {"Ana", "Ben"}
    rows[rosters.id][1]["teamid"] = "999"

    again = run(db_session, project, mapping, rosters)

    assert again.status == "completed", again.failures
    assert players(db_session) == {"Ana"}


def test_saving_refuses_row_requires_target_where_it_cannot_apply(
    db_session: Session, project: Project, league
) -> None:
    _namespace, _teams, rosters, team_mapping, _rows = league
    by_mapping = {
        "relationship_type": "played_for",
        "source_columns": ["teamid"],
        "target_mapping_id": str(team_mapping.id),
        "target_identity_columns": ["team_key"],
        "row_requires_target": True,
    }
    refusals = {
        "mapping target": (
            roster_config(rosters, by_mapping),
            "applies only to a target found by target_identifier_namespace",
        ),
        "not a flag": (
            roster_config(rosters, roster_relationship(row_requires_target="yes")),
            "must be true or false",
        ),
        "aggregated": (
            roster_config(
                rosters,
                roster_relationship(row_requires_target=True),
                aggregation="aggregate_per_identity",
            ),
            "requires aggregation row_per_entity",
        ),
    }
    for label, (config, message) in refusals.items():
        with pytest.raises(MappingValidationError, match=message):
            approve(db_session, project, rosters, config)
        db_session.rollback()
        assert label
