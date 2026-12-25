"""Relationship refresh: re-resolve a mapping's relationships against its targets' outputs.

The season scenario's Players mapping is a time-series mapping with a
``plays_for`` relationship to the Teams mapping, the shape players
and box scores take. The incident it reproduces: a merge left a team's tabular
contribution on a record that is no longer live, so the players run could not
resolve that team, and once the contribution was repaired nothing short of an
hours-long rebuild brought the links back. A refresh must:

- add exactly the links that now resolve and leave every other output alone;
- equal what a full rebuild produces;
- write nothing when nothing changed;
- remove links whose target no longer resolves;
- refuse when the source or mapping changed, or when there is no completed run.
"""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_scope import project_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.models.tables.tabular_ontology import (
    TabularOntologyMapping,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology import tabular_mapping
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.tests.acceptance.branches import scenario as season
from backend.tests.acceptance.branches.season_ingest import (
    add_mapping,
    players_mapping_config,
    run_materialization,
)
from backend.tests.integration.operations.test_transaction_changes import ledger  # noqa: F401

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]

LEDGER_ENV = "LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE"


@pytest.fixture(params=["legacy", "compact"])
def world(
    request: pytest.FixtureRequest,
    db_session: Session,
    project: Project,
    ledger,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> dict[str, Any]:
    """Main with Teams materialized and a Players mapping over the box scores."""

    state = season.build_main(db_session, project, ledger, monkeypatch)
    # The evidence shapes production has written: physical edges with generic
    # contributions (legacy) or with compact assertions (compact).
    monkeypatch.setenv(LEDGER_ENV, request.param)
    players = add_mapping(
        db_session, state.box_table, players_mapping_config(state), branch_id=None
    )
    return {"state": state, "players": players}


def _strand_team(session: Session, state: Any, team: str) -> uuid.UUID:
    """Point a team's tabular contribution at an archived record (what the merge did)."""

    archived = Entity(
        tenant_id=state.project.tenant_id,
        project_id=state.project.id,
        entity_type="team",
        canonical_name=f"{team} (working copy)",
        aliases=[],
        properties={},
        archived_at=datetime.now(timezone.utc),
    )
    session.add(archived)
    session.flush()
    session.execute(
        text(
            "UPDATE entity_tabular_contributions SET entity_id = :archived "
            "WHERE mapping_id = :mapping AND entity_id = :team AND relationship_id IS NULL"
        ),
        {"archived": archived.id, "mapping": state.teams_mapping.id, "team": state.teams[team]},
    )
    session.commit()
    return archived.id


def _restore_team(session: Session, state: Any, team: str, archived: uuid.UUID) -> None:
    session.execute(
        text(
            "UPDATE entity_tabular_contributions SET entity_id = :team "
            "WHERE mapping_id = :mapping AND entity_id = :archived"
        ),
        {"archived": archived, "mapping": state.teams_mapping.id, "team": state.teams[team]},
    )
    session.commit()


def _refresh(session: Session, state: Any, mapping: TabularOntologyMapping) -> Any:
    run = enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=state.box_table,
        tenant_id=state.project.tenant_id,
        actor_id=state.project.owner_id,
        relationship_refresh=True,
    )
    session.commit()
    run.status = "running"
    session.add(run)
    session.commit()
    result = tabular_mapping.materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=state.box_table,
        tenant_id=state.project.tenant_id,
        actor_id=state.project.owner_id,
        existing_run=run,
    )
    session.commit()
    session.refresh(result)
    return result


def _plays_for(session: Session, state: Any) -> set[tuple[str, str]]:
    names = {entity_id: name for name, entity_id in {**state.teams}.items()}
    rows = session.execute(
        text(
            "SELECT p.canonical_name, r.to_entity_id FROM entity_relationships r "
            "JOIN entities p ON p.id = r.from_entity_id "
            "WHERE r.project_id = :project AND r.relationship_type = 'plays_for' "
            "AND r.project_branch_id IS NULL"
        ),
        {"project": state.project.id},
    ).all()
    return {(player, names.get(team, str(team))) for player, team in rows}


def _output_versions(session: Session, state: Any) -> dict[str, set[tuple[Any, ...]]]:
    """Every graph output row with its last write time, for a no-write comparison."""

    params = {"project": state.project.id}
    return {
        "entities": set(
            session.execute(
                text("SELECT id, updated_at FROM entities WHERE project_id = :project"), params
            ).all()
        ),
        "edges": set(
            session.execute(
                text(
                    "SELECT id, updated_at, valid_from, valid_to FROM entity_relationships "
                    "WHERE project_id = :project"
                ),
                params,
            ).all()
        ),
        "contributions": set(
            session.execute(
                text(
                    "SELECT id, updated_at FROM ontology_relationship_contributions "
                    "WHERE project_id = :project"
                ),
                params,
            ).all()
        ),
        "assertions": set(
            session.execute(
                text(
                    "SELECT a.assertion_id, a.relationship_id, a.evidence_id "
                    "FROM tabular_relationship_assertions a JOIN entity_relationships r "
                    "ON r.id = a.relationship_id WHERE r.project_id = :project"
                ),
                params,
            ).all()
        ),
        "tabular": set(
            session.execute(
                text(
                    "SELECT id, updated_at FROM entity_tabular_contributions "
                    "WHERE project_id = :project"
                ),
                params,
            ).all()
        ),
    }


def test_a_refresh_adds_the_links_a_repaired_target_now_resolves(
    world: dict[str, Any], db_session: Session
) -> None:
    state, players = world["state"], world["players"]
    archived = _strand_team(db_session, state, "Ducks")
    parent = run_materialization(db_session, state.project, players, state.box_table)
    assert ("Dee Moss", "Ducks") not in _plays_for(db_session, state)
    assert parent.unresolved_target_count > 0
    _restore_team(db_session, state, "Ducks", archived)
    before = _output_versions(db_session, state)
    links_before = _plays_for(db_session, state)

    refresh = _refresh(db_session, state, players)

    assert refresh.status == "completed", refresh.error
    links = _plays_for(db_session, state)
    assert links == links_before | {("Dee Moss", "Ducks")}
    assert refresh.unresolved_target_count == 0
    after = _output_versions(db_session, state)
    # The parent's entities and their tabular contributions are untouched,
    # and every edge that already existed keeps its stored version.
    assert after["entities"] == before["entities"]
    assert after["tabular"] == before["tabular"]
    assert before["edges"] <= after["edges"]
    plan = refresh.execution_options["relationship_refresh"]
    assert plan["parent_run_id"] == str(parent.id)
    assert plan["deleted_edges"] == 0
    assert refresh.execution_options["output_parent_run_id"] == str(parent.id)
    assert refresh.entity_count == parent.entity_count

    # A full rebuild of the same inputs produces the same graph.
    rebuilt = run_materialization(db_session, state.project, players, state.box_table)
    assert rebuilt.status == "completed"
    assert _plays_for(db_session, state) == links
    assert rebuilt.relationship_count == refresh.relationship_count


def test_a_refresh_with_nothing_to_change_writes_nothing(
    world: dict[str, Any], db_session: Session
) -> None:
    state, players = world["state"], world["players"]
    run_materialization(db_session, state.project, players, state.box_table)
    before = _output_versions(db_session, state)

    refresh = _refresh(db_session, state, players)

    assert refresh.status == "completed", refresh.error
    assert _output_versions(db_session, state) == before
    plan = refresh.execution_options["relationship_refresh"]
    assert plan["deleted_contributions"] == plan["deleted_edges"] == 0


def test_a_refresh_removes_links_whose_target_no_longer_resolves(
    world: dict[str, Any], db_session: Session
) -> None:
    state, players = world["state"], world["players"]
    run_materialization(db_session, state.project, players, state.box_table)
    assert ("Ada Lane", "Badgers") in _plays_for(db_session, state)
    _strand_team(db_session, state, "Badgers")

    refresh = _refresh(db_session, state, players)

    assert refresh.status == "completed", refresh.error
    links = _plays_for(db_session, state)
    assert not any(team == "Badgers" for _player, team in links)
    assert ("Dee Moss", "Ducks") in links
    assert refresh.unresolved_target_count > 0
    assert refresh.execution_options["relationship_refresh"]["deleted_edges"] > 0


def test_a_refresh_refuses_a_changed_source_or_a_missing_parent(
    world: dict[str, Any], db_session: Session
) -> None:
    state, players = world["state"], world["players"]
    with pytest.raises(ValueError, match="completed run"):
        enqueue_materialization_run(
            db_session,
            mapping=players,
            datatable=state.box_table,
            tenant_id=state.project.tenant_id,
            actor_id=state.project.owner_id,
            relationship_refresh=True,
        )
    db_session.rollback()
    run_materialization(db_session, state.project, players, state.box_table)
    appended = [season.box_row(season.PLAYERS[0], "2026-01-24", 30)]
    state.commit_source("append", appended, state.base_transaction)
    state.rows[state.box_table.id].extend(appended)
    db_session.commit()
    db_session.refresh(state.box_table)
    with pytest.raises(ValueError, match="source table changed"):
        enqueue_materialization_run(
            db_session,
            mapping=players,
            datatable=state.box_table,
            tenant_id=state.project.tenant_id,
            actor_id=state.project.owner_id,
            relationship_refresh=True,
        )
    with pytest.raises(ValueError, match="cannot also be a rebuild"):
        enqueue_materialization_run(
            db_session,
            mapping=players,
            datatable=state.box_table,
            tenant_id=state.project.tenant_id,
            actor_id=state.project.owner_id,
            relationship_refresh=True,
            force_rebuild=True,
        )


def test_a_refresh_refuses_bundled_relationship_outputs(
    db_session: Session,
    project: Project,
    ledger,  # noqa: F811
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    state = season.build_main(db_session, project, ledger, monkeypatch)
    players = add_mapping(
        db_session, state.box_table, players_mapping_config(state), branch_id=None
    )
    # The scenario's sources run in the bundled ledger, which compiles this shape.
    run_materialization(db_session, state.project, players, state.box_table)
    bundled = db_session.execute(
        text("SELECT count(*) FROM tabular_relationship_bundles WHERE mapping_id = :mapping"),
        {"mapping": players.id},
    ).scalar_one()
    assert bundled > 0

    refresh = _refresh(db_session, state, players)

    assert refresh.status == "failed"
    assert "bundled relationship outputs" in (refresh.error or "")
    with project_branch_scope(None):
        assert db_session.get(TabularOntologyMaterializationRun, refresh.id) is not None


def test_a_refresh_interrupted_midway_completes_on_the_next_one(
    world: dict[str, Any], db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A refresh does not resume: the next one finds what the first wrote already present."""

    from backend.modules.ontology.tabular_mapping.materialization import batching, refresh_run

    state, players = world["state"], world["players"]
    archived = _strand_team(db_session, state, "Ducks")
    run_materialization(db_session, state.project, players, state.box_table)
    _restore_team(db_session, state, "Ducks", archived)
    expected = _plays_for(db_session, state) | {("Dee Moss", "Ducks")}
    monkeypatch.setattr(refresh_run, "DEFAULT_ROW_WRITE_BATCH_SIZE", 2)
    drain = batching.MaterializedRowBatchWriter.drain
    calls = {"count": 0}

    def failing_drain(self: Any, result: Any) -> None:
        calls["count"] += 1
        if calls["count"] == 3:
            raise RuntimeError("worker lost mid-refresh")
        drain(self, result)

    monkeypatch.setattr(batching.MaterializedRowBatchWriter, "drain", failing_drain)
    with pytest.raises(RuntimeError, match="worker lost"):
        _refresh(db_session, state, players)
    db_session.rollback()
    db_session.execute(
        text(
            "UPDATE tabular_ontology_materialization_runs SET status = 'failed' "
            "WHERE mapping_id = :mapping AND status = 'running'"
        ),
        {"mapping": players.id},
    )
    db_session.commit()
    monkeypatch.setattr(batching.MaterializedRowBatchWriter, "drain", drain)

    refresh = _refresh(db_session, state, players)

    assert refresh.status == "completed", refresh.error
    assert _plays_for(db_session, state) == expected
    duplicates = db_session.execute(
        text(
            "SELECT from_entity_id, to_entity_id, relationship_type, count(*) "
            "FROM entity_relationships WHERE project_id = :project "
            "GROUP BY 1, 2, 3 HAVING count(*) > 1"
        ),
        {"project": state.project.id},
    ).all()
    assert duplicates == []
    duplicate_evidence = db_session.execute(
        text(
            "SELECT contribution_key, count(*) FROM ontology_relationship_contributions "
            "WHERE project_id = :project GROUP BY 1 HAVING count(*) > 1"
        ),
        {"project": state.project.id},
    ).all()
    assert duplicate_evidence == []


def _rebuild_failing_at(
    session: Session,
    state: Any,
    mapping: TabularOntologyMapping,
    monkeypatch: pytest.MonkeyPatch,
    arm: Any,
) -> TabularOntologyMaterializationRun:
    """A forced rebuild whose worker dies where ``arm(patch)`` makes it, left ``failed``."""

    run = enqueue_materialization_run(
        session,
        mapping=mapping,
        datatable=state.box_table,
        tenant_id=state.project.tenant_id,
        actor_id=state.project.owner_id,
        force_rebuild=True,
    )
    session.commit()
    run.status = "running"
    session.add(run)
    session.commit()
    run_id = run.id

    with monkeypatch.context() as patch:
        arm(patch)
        with pytest.raises(MemoryError):
            tabular_mapping.materialize_tabular_ontology_mapping(
                session,
                mapping=mapping,
                datatable=state.box_table,
                tenant_id=state.project.tenant_id,
                actor_id=state.project.owner_id,
                existing_run=run,
            )
    session.rollback()
    session.execute(
        text("UPDATE tabular_ontology_materialization_runs SET status = 'failed' WHERE id = :run"),
        {"run": run_id},
    )
    session.commit()
    return session.get(TabularOntologyMaterializationRun, run_id)


def _out_of_memory(*_args: Any, **_kwargs: Any) -> Any:
    raise MemoryError("could not allocate block")


def test_a_rebuild_that_failed_before_writing_does_not_block_a_refresh(
    world: dict[str, Any], db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """A rebuild ran out of memory preparing rows, then
    the next queued one was cancelled; neither wrote anything."""

    from backend.modules.ontology.tabular_mapping.materialization import core

    state, players = world["state"], world["players"]
    archived = _strand_team(db_session, state, "Ducks")
    parent = run_materialization(db_session, state.project, players, state.box_table)
    _restore_team(db_session, state, "Ducks", archived)
    failed = _rebuild_failing_at(
        db_session,
        state,
        players,
        monkeypatch,
        arm=lambda patch: patch.setattr(core, "prepare_rows_with_durable_resume", _out_of_memory),
    )
    cancelled = enqueue_materialization_run(
        db_session,
        mapping=players,
        datatable=state.box_table,
        tenant_id=state.project.tenant_id,
        actor_id=state.project.owner_id,
        force_rebuild=True,
    )
    cancelled.status = "cancelled"
    db_session.add(cancelled)
    db_session.commit()

    refresh = _refresh(db_session, state, players)

    assert refresh.status == "completed", refresh.error
    assert refresh.execution_options["relationship_refresh"]["parent_run_id"] == str(parent.id)
    assert ("Dee Moss", "Ducks") in _plays_for(db_session, state)
    assert failed.status == "failed"


def test_a_rebuild_that_committed_output_still_blocks_a_refresh(
    world: dict[str, Any], db_session: Session, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Once an output checkpoint commits, the parent's outputs may have changed.

    The worker commits its projection run with its first output checkpoint, so
    a committed projection tagged with the failed run is what such a run leaves.
    (A direct call commits nothing until it completes, so this failed run left
    nothing; the row stands in for the worker's committed checkpoint.)
    """

    from backend.modules.ontology.tabular_mapping.materialization import core

    state, players = world["state"], world["players"]
    parent = run_materialization(db_session, state.project, players, state.box_table)
    failed = _rebuild_failing_at(
        db_session,
        state,
        players,
        monkeypatch,
        arm=lambda patch: patch.setattr(
            core, "load_existing_materialization_state", _out_of_memory
        ),
    )
    db_session.execute(
        text(
            "INSERT INTO ontology_projection_runs "
            "SELECT (jsonb_populate_record(NULL::ontology_projection_runs, to_jsonb(p) "
            "|| jsonb_build_object('id', gen_random_uuid(), 'status', 'failed', 'metadata_json', "
            "p.metadata_json || jsonb_build_object('tabular_materialization_run_id', "
            "CAST(:failed AS text))))).* "
            "FROM ontology_projection_runs p "
            "WHERE p.metadata_json->>'tabular_materialization_run_id' = :parent"
        ),
        {"failed": str(failed.id), "parent": str(parent.id)},
    )
    db_session.commit()

    with pytest.raises(ValueError, match="completed run"):
        enqueue_materialization_run(
            db_session,
            mapping=players,
            datatable=state.box_table,
            tenant_id=state.project.tenant_id,
            actor_id=state.project.owner_id,
            relationship_refresh=True,
        )
