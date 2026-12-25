"""Single-valued relationships of snapshot feeds keep only the latest row's target.

A daily snapshot table lists each game once per snapshot. When a later
snapshot swaps a neutral-site game's home and away teams, the game must end
with the newer snapshot's teams, one ``home_team`` and one ``away_team`` edge,
instead of accumulating both versions.
"""

from __future__ import annotations

from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.modules.ontology.tabular_mapping as tabular_mapping_service
from backend.models.knowledge.relationship_type_definitions import RelationshipTypeDefinition
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.modules.ontology.tabular_mapping.common import schema_fingerprint
from backend.modules.ontology.tabular_mapping.materialization import (
    aggregate_relationships,
    latest_relationship_rows,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _datatable,
    _mapping,
    _patch_rows,
    _seed_ontology,
)
from backend.tests.integration.tabular.test_tabular_time_series_relationships import (  # noqa: F401
    _install_native_sql_helpers,
    _synthetic_sources_skip_cache,
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = pytest.mark.integration

# legacy and compact take the per-row ORM path, bundled with dict rows takes the
# compiled Python path, and bundled with Arrow rows takes the native path.
PATHS = ["legacy", "compact", "bundled", "native"]

TEAMS = [
    {"team_id": "slu", "name": "Saint Louis"},
    {"team_id": "miz", "name": "Missouri"},
    {"team_id": "ku", "name": "Kansas"},
    {"team_id": "ksu", "name": "Kansas State"},
]


def _snapshot(snapshot: str, game_id: str, game_date: str, home: str, away: str) -> dict:
    return {
        "game_id": game_id,
        "game_date": game_date,
        "snapshot_at": snapshot,
        "homeid": home,
        "awayid": away,
        "home_score": "70",
    }


FIRST_SNAPSHOT = [
    _snapshot("2026-11-05", "g1", "2026-11-06", "slu", "miz"),
    _snapshot("2026-11-05", "g2", "2026-11-07", "ku", "ksu"),
]
SECOND_SNAPSHOT = [
    # The neutral-site game swaps home and away in the newer snapshot.
    _snapshot("2026-11-06", "g1", "2026-11-06", "miz", "slu"),
    _snapshot("2026-11-06", "g2", "2026-11-07", "ku", "ksu"),
]


@pytest.fixture(autouse=True)
def _small_scratch_reserve(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(latest_relationship_rows, "_FREE_RESERVE_BYTES", 32 * 1024 * 1024)


def _seed_types(session: Session, project: Project, *, involves_cardinality: str) -> None:
    _seed_ontology(
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["team", "game"],
    )
    for name, cardinality in (
        ("home_team", "many_to_one"),
        ("away_team", "many_to_one"),
        ("game_involves_team", involves_cardinality),
    ):
        session.add(
            RelationshipTypeDefinition(
                tenant_id=project.tenant_id,
                project_id=project.id,
                name=name,
                display_name=name.replace("_", " ").title(),
                from_entity_type="game",
                to_entity_type="team",
                cardinality=cardinality,
                properties=[],
            )
        )
    session.commit()


def _relationship(kind: str, column: str, teams_mapping: TabularOntologyMapping) -> dict:
    return {
        "relationship_type": kind,
        "source_columns": [column],
        "target_mapping_id": str(teams_mapping.id),
        "target_identity_columns": ["team_id"],
    }


def _games_mapping(
    session: Session,
    table,
    teams_mapping: TabularOntologyMapping,
    *,
    aggregation: str = "time_series",
    involves: bool = False,
) -> TabularOntologyMapping:
    relationships = [
        _relationship("home_team", "homeid", teams_mapping),
        _relationship("away_team", "awayid", teams_mapping),
    ]
    if involves:
        relationships.append(_relationship("game_involves_team", "homeid", teams_mapping))
    config: dict[str, Any] = {
        "entity_type": "game",
        "display_name": "Game",
        "identity_columns": ["game_id"],
        "name_column": None,
        "property_mappings": [],
        "relationship_mappings": relationships,
        "schema_fingerprint": schema_fingerprint(table),
        "aggregation": aggregation,
    }
    if aggregation == "time_series":
        config["time_series_properties"] = [
            {
                "property": "home_score",
                "timestamp_column": "game_date",
                "value_column": "home_score",
                "value_type": "number",
            }
        ]
    else:
        config["property_mappings"] = [{"column": "home_score", "property": "home_score"}]
    mapping = TabularOntologyMapping(
        tenant_id=table.tenant_id,
        project_id=table.project_id,
        datatable_id=table.id,
        version=1,
        status="active",
        name="Games mapping",
        schema_fingerprint=schema_fingerprint(table),
        mapping_config=config,
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


class Feed:
    """Two tables whose rows the test can replace between runs."""

    def __init__(
        self,
        session: Session,
        project: Project,
        monkeypatch: pytest.MonkeyPatch,
        path: str,
        *,
        involves_cardinality: str = "many_to_many",
    ) -> None:
        monkeypatch.setenv(
            "LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", "bundled" if path == "native" else path
        )
        _seed_types(session, project, involves_cardinality=involves_cardinality)
        self.session, self.project = session, project
        self.teams = _datatable(
            session,
            project,
            name="Teams",
            columns=[{"name": "team_id", "type": "TEXT"}, {"name": "name", "type": "TEXT"}],
            pk_columns=["team_id"],
            row_count=len(TEAMS),
        )
        self.games = _datatable(
            session,
            project,
            name="Game snapshots",
            columns=[
                {"name": "game_id", "type": "TEXT"},
                {"name": "game_date", "type": "TEXT"},
                {"name": "snapshot_at", "type": "TEXT"},
                {"name": "homeid", "type": "TEXT"},
                {"name": "awayid", "type": "TEXT"},
                {"name": "home_score", "type": "NUMERIC"},
            ],
            pk_columns=["game_id", "snapshot_at"],
            row_count=4,
        )
        self.rows: dict[Any, list[dict[str, Any]]] = {
            self.teams.id: TEAMS,
            self.games.id: list(FIRST_SNAPSHOT),
        }
        if path == "native":
            monkeypatch.setattr(
                tabular_mapping_service,
                "open_row_stream",
                fake_arrow_open_row_stream_by_table(self.rows),
            )
        else:
            _patch_rows(monkeypatch, self.rows)
        self.teams_mapping = _mapping(
            session,
            self.teams,
            entity_type="team",
            identity_columns=["team_id"],
            name_column="name",
        )
        self.run(self.teams_mapping, self.teams)

    def set_games(self, rows: list[dict[str, Any]]) -> None:
        self.rows[self.games.id][:] = rows

    def run(self, mapping: TabularOntologyMapping, table) -> Any:
        run = materialize_tabular_ontology_mapping(
            self.session,
            mapping=mapping,
            datatable=table,
            tenant_id=self.project.tenant_id,
            actor_id=self.project.owner_id,
        )
        assert run.status == "completed", run.failures
        assert run.failed_row_count == 0, run.failures
        return run

    def game_ids(self) -> dict[str, Any]:
        rows = self.session.execute(
            text(
                "SELECT contribution.identity_values->>'game_id' AS game_id, "
                "contribution.entity_id FROM entity_tabular_contributions contribution "
                "WHERE contribution.datatable_id = :table AND contribution.relationship_id IS NULL"
            ),
            {"table": self.games.id},
        ).all()
        return {row.game_id: row.entity_id for row in rows}


def _team_edges(feed: Feed, kind: str) -> list[tuple[str, str, str]]:
    games = {entity_id: game_id for game_id, entity_id in feed.game_ids().items()}
    rows = feed.session.execute(
        text(
            "SELECT edge.from_entity_id, team.canonical_name, edge.valid_from "
            "FROM ontology_relationship_edges edge "
            "JOIN entities team ON team.id = edge.to_entity_id "
            "WHERE edge.project_id = :project_id AND edge.relationship_type = :kind"
        ),
        {"project_id": feed.project.id, "kind": kind},
    ).all()
    return sorted(
        (
            games[row.from_entity_id],
            str(row.canonical_name),
            row.valid_from.date().isoformat() if row.valid_from else "",
        )
        for row in rows
    )


def _stale_cleanup(session: Session, run_id: Any) -> dict[str, Any]:
    stages = session.execute(
        text(
            "SELECT stage_statuses FROM ontology_projection_runs "
            "WHERE metadata_json->>'tabular_materialization_run_id' = :run_id"
        ),
        {"run_id": str(run_id)},
    ).scalars()
    details: dict[str, Any] = {}
    for statuses in stages:
        entry = (statuses or {}).get("stale_cleanup") or {}
        details.update(entry.get("details") or {})
    return details


def _assert_retired_with_provenance(feed: Feed, path: str, mapping, run) -> None:
    """The superseded edges left through the normal stale-output path of ``run``."""
    if path in {"legacy", "compact"}:
        cleanup = _stale_cleanup(feed.session, run.id)
        assert cleanup.get("stale_relationship_edges", 0) >= 2, cleanup
        return
    bundle = feed.session.execute(
        text(
            "SELECT bundle.relationship_projection_run_id, bundle.target_entity_ids "
            "FROM tabular_relationship_bundles bundle "
            "WHERE bundle.mapping_id = :mapping_id AND bundle.source_entity_id = :game"
        ),
        {"mapping_id": mapping.id, "game": feed.game_ids()["g1"]},
    ).one()
    projection = feed.session.execute(
        text(
            "SELECT id FROM ontology_projection_runs "
            "WHERE metadata_json->>'tabular_materialization_run_id' = :run_id"
        ),
        {"run_id": str(run.id)},
    ).scalars()
    assert bundle.relationship_projection_run_id in set(projection)
    assert len(bundle.target_entity_ids) == 2


@pytest.mark.parametrize("path", PATHS)
def test_newer_snapshot_supersedes_single_valued_targets(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    feed = Feed(db_session, project, monkeypatch, path)
    games_mapping = _games_mapping(db_session, feed.games, feed.teams_mapping)
    feed.run(games_mapping, feed.games)
    assert _team_edges(feed, "home_team") == [
        ("g1", "Saint Louis", "2026-11-06"),
        ("g2", "Kansas", "2026-11-07"),
    ]

    feed.set_games([*FIRST_SNAPSHOT, *SECOND_SNAPSHOT])
    run = feed.run(games_mapping, feed.games)

    assert _team_edges(feed, "home_team") == [
        ("g1", "Missouri", "2026-11-06"),
        ("g2", "Kansas", "2026-11-07"),
    ]
    assert _team_edges(feed, "away_team") == [
        ("g1", "Saint Louis", "2026-11-06"),
        ("g2", "Kansas State", "2026-11-07"),
    ]
    _assert_retired_with_provenance(feed, path, games_mapping, run)
    if path == "native":
        timings = (run.execution_options or {}).get("stage_timings", {})
        assert "runtime.relationship_compile_native" in timings.get("seconds", {})
        assert timings["items"]["runtime.relationship_latest_row_superseded"] == 4


@pytest.mark.parametrize("path", PATHS)
def test_rematerializing_doubled_state_retires_superseded_edges(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    feed = Feed(db_session, project, monkeypatch, path)
    games_mapping = _games_mapping(db_session, feed.games, feed.teams_mapping)
    feed.set_games([*FIRST_SNAPSHOT, *SECOND_SNAPSHOT])
    # Reproduce the state the materializer left before single-valued types
    # superseded older rows: both snapshots' teams on the swapped game.
    with monkeypatch.context() as unfixed:
        unfixed.setattr(
            aggregate_relationships,
            "latest_row_selection",
            lambda *_args, **_kwargs: latest_relationship_rows.EMPTY_SELECTION,
        )
        feed.run(games_mapping, feed.games)
    assert _team_edges(feed, "home_team") == [
        ("g1", "Missouri", "2026-11-06"),
        ("g1", "Saint Louis", "2026-11-06"),
        ("g2", "Kansas", "2026-11-07"),
    ]

    run = feed.run(games_mapping, feed.games)

    assert _team_edges(feed, "home_team") == [
        ("g1", "Missouri", "2026-11-06"),
        ("g2", "Kansas", "2026-11-07"),
    ]
    assert _team_edges(feed, "away_team") == [
        ("g1", "Saint Louis", "2026-11-06"),
        ("g2", "Kansas State", "2026-11-07"),
    ]
    _assert_retired_with_provenance(feed, path, games_mapping, run)


@pytest.mark.parametrize("path", PATHS)
def test_rows_with_their_own_interval_each_keep_their_latest_target(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    """A rescheduled game carries two intervals: one edge per interval, latest row each."""
    feed = Feed(db_session, project, monkeypatch, path)
    games_mapping = _games_mapping(db_session, feed.games, feed.teams_mapping)
    feed.set_games(
        [
            _snapshot("2026-11-04", "g1", "2026-11-06", "slu", "miz"),
            _snapshot("2026-11-05", "g1", "2026-11-06", "ku", "miz"),
            _snapshot("2026-11-06", "g1", "2026-11-09", "miz", "slu"),
            # A blank target never erases the earlier row's real one.
            _snapshot("2026-11-07", "g1", "2026-11-09", "", "slu"),
        ]
    )
    feed.run(games_mapping, feed.games)
    assert _team_edges(feed, "home_team") == [
        ("g1", "Kansas", "2026-11-06"),
        ("g1", "Missouri", "2026-11-09"),
    ]
    assert _team_edges(feed, "away_team") == [
        ("g1", "Missouri", "2026-11-06"),
        ("g1", "Saint Louis", "2026-11-09"),
    ]


@pytest.mark.parametrize("path", PATHS)
def test_multi_valued_type_keeps_every_snapshot_target(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    feed = Feed(db_session, project, monkeypatch, path)
    games_mapping = _games_mapping(db_session, feed.games, feed.teams_mapping, involves=True)
    feed.set_games([*FIRST_SNAPSHOT, *SECOND_SNAPSHOT])
    with monkeypatch.context() as unfixed:
        unfixed.setattr(
            aggregate_relationships,
            "latest_row_selection",
            lambda *_args, **_kwargs: latest_relationship_rows.EMPTY_SELECTION,
        )
        feed.run(games_mapping, feed.games)
    before = _team_edges(feed, "game_involves_team")

    feed.run(games_mapping, feed.games)

    assert before == [
        ("g1", "Missouri", "2026-11-06"),
        ("g1", "Saint Louis", "2026-11-06"),
        ("g2", "Kansas", "2026-11-07"),
    ]
    assert _team_edges(feed, "game_involves_team") == before
    assert _team_edges(feed, "home_team") == [
        ("g1", "Missouri", "2026-11-06"),
        ("g2", "Kansas", "2026-11-07"),
    ]


@pytest.mark.parametrize("path", PATHS)
def test_one_row_per_entity_mapping_skips_selection_and_is_unchanged(
    db_session: Session, project: Project, monkeypatch: pytest.MonkeyPatch, path: str
) -> None:
    lookups: list[Any] = []
    original = latest_relationship_rows.single_valued_relationship_types

    def spy(*args: Any, **kwargs: Any) -> frozenset[str]:
        lookups.append(kwargs)
        return original(*args, **kwargs)

    monkeypatch.setattr(latest_relationship_rows, "single_valued_relationship_types", spy)
    feed = Feed(db_session, project, monkeypatch, path)
    games_mapping = _games_mapping(
        db_session, feed.games, feed.teams_mapping, aggregation="row_per_entity"
    )
    feed.set_games(list(SECOND_SNAPSHOT))
    feed.run(games_mapping, feed.games)

    assert lookups == []
    assert _team_edges(feed, "home_team") == [("g1", "Missouri", ""), ("g2", "Kansas", "")]
    assert _team_edges(feed, "away_team") == [
        ("g1", "Saint Louis", ""),
        ("g2", "Kansas State", ""),
    ]
