"""A realistic branch build, shaped like a sports season rebuild.

Main starts with a Teams table and mapping, materialized on Main. A branch then:

- creates a Players mapping over Main's native Box scores table (a time-series
  mapping with a property, row provenance and a bundled
  ``plays_for`` relationship to Main's teams) and materializes it on the branch;
- writes physical relationships (``rival_of`` between two Main teams,
  ``teammate_of`` between two branch players, both dated);
- edits a Main team (copy-on-write);
- resolves two player records to one canonical entity with an identity graph
  revision created and activated on the branch;
- creates a datatable, archives another, uploads a file and records lineage.

Everything is committed and merged through the worker path. The scenario keeps
the ids a view capture needs and the ledger's working-copy -> Main id map, so a
branch view and a Main view can be compared id for id.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.project_branches import ProjectBranch, ProjectBranchChange
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
)
from backend.modules.project_branches.merge import (
    claim_branch_run,
    complete_branch_run,
    execute_branch_run,
)
from backend.tests.acceptance.branches.branch_work import (
    datatables_and_lineage,
    duplicate_team,
    edit_ducks,
    physical_relationships,
    resolve,
    upload_files,
)
from backend.tests.acceptance.branches.season_ingest import (
    add_mapping,
    patch_sources,
    players_mapping_config,
    run_materialization,
)
from backend.tests.integration.branches.branch_merge_helpers import commit_everything
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _seed_ontology,
)
from backend.tests.support.branch_worker import branch_worker_scope

TEAMS = [
    {"team_id": "t1", "team_name": "Badgers", "conference": "Big Ten"},
    {"team_id": "t2", "team_name": "Wolverines", "conference": "Big Ten"},
    {"team_id": "t3", "team_name": "Ducks", "conference": "Big Ten"},
]
# (player_id, name, team, position); p5 and p6 are one person under two ids.
PLAYERS = [
    ("p1", "Ada Lane", "t1", "guard"),
    ("p2", "Ben Ortiz", "t1", "forward"),
    ("p3", "Cy Park", "t2", "center"),
    ("p4", "Dee Moss", "t3", "guard"),
    ("p5", "John Smith", "t2", "forward"),
    ("p6", "J. Smith", "t2", "forward"),
]
GAME_DATES = ["2026-01-10", "2026-01-17"]


def box_row(player: tuple[str, str, str, str], game_date: str, points: int) -> dict[str, str]:
    player_id, name, team_id, position = player
    return {
        "player_id": player_id,
        "player_name": name,
        "team_id": team_id,
        "position": position,
        "game_date": game_date,
        "points": str(points),
    }


def box_rows() -> list[dict[str, str]]:
    return [
        box_row(player, game_date, 10 + index * 3 + game)
        for index, player in enumerate(PLAYERS)
        for game, game_date in enumerate(GAME_DATES)
    ]


@dataclass
class Scenario:
    project: Project
    teams_mapping: TabularOntologyMapping
    box_table: DataTable
    box_table_id: uuid.UUID = field(init=False)
    rows: dict[uuid.UUID, list[dict[str, Any]]]
    commit_source: Any
    base_transaction: Any
    branch: ProjectBranch | None = None
    teams: dict[str, uuid.UUID] = field(default_factory=dict)
    players: dict[str, uuid.UUID] = field(default_factory=dict)
    scouting_table_id: uuid.UUID | None = None
    archived_table_id: uuid.UUID | None = None
    file_id: uuid.UUID | None = None
    archived_file_id: uuid.UUID | None = None
    edited_team_copy_id: uuid.UUID | None = None
    revision_id: uuid.UUID | None = None
    #: working-copy id -> the Main id it lands in, from the branch ledger.
    logical_ids: dict[uuid.UUID, uuid.UUID] = field(default_factory=dict)
    #: Ids of branch rows (their ORM objects go stale once the branch merges).
    players_mapping_id: uuid.UUID | None = None
    branch_run_id: uuid.UUID | None = None
    #: Entity types with a copy-on-write edit (their latest time is the merge's).
    stamped_types: set[str] = field(default_factory=set)

    def __post_init__(self) -> None:
        self.box_table_id = self.box_table.id

    @property
    def headers(self) -> dict[str, str]:
        return {"X-Lodge-Branch-Id": str(self.branch.id)}


def entity_ids(session: Session, project: Project, entity_type: str) -> dict[str, uuid.UUID]:
    rows = session.exec(
        select(Entity)
        .where(col(Entity.project_id) == project.id)
        .where(col(Entity.entity_type) == entity_type)
        .execution_options(include_all_project_branches=True)
    ).all()
    return {row.canonical_name: row.id for row in rows}


def build_main(
    session: Session, project: Project, ledger: Any, monkeypatch: pytest.MonkeyPatch
) -> Scenario:
    """Main's state before the branch: teams materialized, box scores committed."""

    _seed_ontology(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["player", "team"],
        relationship_types=[
            ("plays_for", "player", "team"),
            ("rival_of", "team", "team"),
            ("teammate_of", "player", "player"),
        ],
    )
    teams_table = _datatable(
        session,
        project,
        name="Teams",
        columns=_columns("team_id", "team_name", "conference"),
        pk_columns=["team_id"],
        row_count=len(TEAMS),
    )
    box_table, commit_source, _blobs, _opened = ledger
    box_table.display_name = "Box scores"
    box_table.columns = _columns(
        "player_id", "player_name", "team_id", "position", "game_date", "points"
    )
    box_table.pk_columns = ["player_id", "game_date"]
    session.add(box_table)
    session.commit()
    rows: dict[uuid.UUID, list[dict[str, Any]]] = {
        teams_table.id: [dict(team) for team in TEAMS],
        box_table.id: box_rows(),
    }
    patch_sources(monkeypatch, rows)
    teams_mapping = add_mapping(
        session,
        teams_table,
        {
            "entity_type": "team",
            "display_name": "Team",
            "identity_columns": ["team_id"],
            "name_column": "team_name",
            "property_mappings": [
                {"property": "conference", "column": "conference", "type": "string"}
            ],
            "relationship_mappings": [],
            "property_provenance_mode": "row",
        },
        branch_id=None,
    )
    run_materialization(session, project, teams_mapping, teams_table)
    base, _ = commit_source("snapshot", rows[box_table.id])
    session.commit()
    return Scenario(
        project=project,
        teams_mapping=teams_mapping,
        box_table=box_table,
        rows=rows,
        commit_source=commit_source,
        base_transaction=base,
        teams=entity_ids(session, project, "team"),
    )


def create_branch(client: TestClient, project: Project, session: Session) -> ProjectBranch:
    response = client.post(
        "/api/admin/pipelines/branches",
        json={"project_id": str(project.id), "name": "Season rebuild"},
    )
    assert response.status_code == 201, response.text
    branch = session.get(ProjectBranch, uuid.UUID(response.json()["id"]))
    assert branch is not None
    return branch


def build_branch(
    session: Session,
    client: TestClient,
    scenario: Scenario,
    *,
    dedup: str = "none",
    edit_before_ingest: bool = False,
) -> Scenario:
    """The branch's work, committed and ready to merge.

    ``dedup`` adds an identity graph revision made and activated on the branch:
    ``"players"`` resolves ``J. Smith`` into ``John Smith``; ``"into_edited"``
    resolves a branch-created ``Oregon Ducks`` into the Ducks the branch
    edited (its working copy); ``"then_edit"`` resolves ``Oregon Ducks`` into
    Main's Ducks first and edits the Ducks afterwards. ``edit_before_ingest``
    edits Ducks before the Players mapping runs, so its bundles target the
    working copy.
    """

    project = scenario.project
    branch = create_branch(client, project, session)
    scenario.branch = branch
    players_mapping = add_mapping(
        session, scenario.box_table, players_mapping_config(scenario), branch_id=branch.id
    )
    scenario.players_mapping_id = players_mapping.id
    with project_branch_scope(branch.id):
        commit_everything(session, branch)
        if edit_before_ingest:
            edit_ducks(session, scenario)
            session.commit()
    scenario.branch_run_id = run_materialization(
        session, project, players_mapping, scenario.box_table, branch_id=branch.id
    ).id
    with project_branch_scope(branch.id):
        scenario.players = entity_ids(session, project, "player")
        physical_relationships(session, scenario)
        if dedup == "then_edit":
            pairs = [(scenario.teams["Ducks"], duplicate_team(session, scenario))]
            scenario.revision_id = resolve(session, scenario, pairs)
            session.commit()
        if not edit_before_ingest:
            edit_ducks(session, scenario)
        datatables_and_lineage(session, scenario)
        session.commit()
    upload_files(session, client, scenario)
    with project_branch_scope(branch.id):
        if dedup == "players":
            pairs = [(scenario.players["John Smith"], scenario.players["J. Smith"])]
            scenario.revision_id = resolve(session, scenario, pairs)
        elif dedup == "into_edited":
            duplicate = duplicate_team(session, scenario)
            pairs = [(scenario.edited_team_copy_id, duplicate)]
            scenario.revision_id = resolve(session, scenario, pairs)
        session.commit()
        commit_everything(session, branch)
    scenario.logical_ids = _working_copies(session, branch)
    return scenario


def _working_copies(session: Session, branch: ProjectBranch) -> dict[uuid.UUID, uuid.UUID]:
    return {
        change.resource_id: change.logical_resource_id
        for change in session.exec(
            select(ProjectBranchChange)
            .where(ProjectBranchChange.branch_id == branch.id)
            .execution_options(include_all_project_branches=True)
        ).all()
        if change.logical_resource_id is not None
        and change.logical_resource_id != change.resource_id
    }


def merge(client: TestClient, session: Session, scenario: Scenario) -> dict[str, Any]:
    """Start the merge through the API and run it the way the worker does.

    Like Check & merge, a refusal for uncommitted changes is answered by
    leaving exactly that many out, as the operator's second confirmation does.
    """

    url = f"/api/admin/pipelines/branches/{scenario.branch.id}/merge-runs"
    started = client.post(url, json={"action": "merge"})
    if started.status_code == 409 and isinstance(started.json()["detail"], dict):
        left_out = started.json()["detail"]["uncommitted"]
        started = client.post(url, json={"action": "merge", "leave_uncommitted": left_out})
    assert started.status_code == 202, started.text
    run = claim_branch_run(session, run_id=uuid.UUID(started.json()["id"]))
    assert run is not None
    with branch_worker_scope(session):
        report = execute_branch_run(session, run=run)
        complete_branch_run(session, run=run, lease_token=run.lease_token, report=report)
    session.expire_all()
    return report


__all__ = [
    "Scenario",
    "box_row",
    "box_rows",
    "build_branch",
    "build_main",
    "entity_ids",
    "merge",
    "patch_sources",
    "run_materialization",
]
