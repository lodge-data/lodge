"""A join table can connect source rows to another project's entities."""

from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from backend.models.knowledge.entities import EntityRelationship
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.join_match_context import (
    join_match_context_fingerprint,
)
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import (
    _columns,
    _datatable,
    _patch_rows,
)
from backend.tests.integration.tabular.test_cross_project_tabular_targets import (
    _approve,
    _entities,
    _player_config,
    _run,
)
from backend.tests.integration.tabular.test_tabular_join_match_resume import _pin_transaction

pytest_plugins = ("backend.tests.integration.tabular.test_cross_project_tabular_targets",)


def _assert_join_table_links_foreign_targets(
    db_session: Session,
    project: Project,
    league,
    monkeypatch,
    *,
    check_context: bool,
    aggregation: str | None = None,
):
    owner, teams_table, players, team_mapping = league
    join_table = _datatable(
        db_session,
        project,
        name="Player teams",
        columns=_columns("player_key", "team_key"),
        row_count=3,
    )
    _patch_rows(
        monkeypatch,
        {
            teams_table.id: [
                {"team_id": "t1", "team_name": "Badgers"},
                {"team_id": "t2", "team_name": "Gophers"},
            ],
            players.id: [
                {"player_id": "p1", "player_name": "Ana", "team_id": ""},
                {"player_id": "p2", "player_name": "Ben", "team_id": ""},
            ],
            join_table.id: [
                {"player_key": "p1", "team_key": "t1"},
                {"player_key": "p1", "team_key": "t2"},
                {"player_key": "p2", "team_key": "t2"},
            ],
        },
    )
    config = _player_config(players, owner, team_mapping)
    if aggregation is not None:
        config["aggregation"] = aggregation
    config["relationship_mappings"][0].update(
        source_columns=["player_id"],
        join_table_id=str(join_table.id),
        join_source_columns=["player_key"],
        join_target_columns=["team_key"],
    )
    mapping = _approve(db_session, project, players, config)

    run = _run(db_session, project, mapping, players)

    assert run.status == "completed", run.failures
    people, teams = _entities(db_session, project), _entities(db_session, owner)
    assert {
        (edge.from_entity_id, edge.to_entity_id)
        for edge in db_session.scalars(select(EntityRelationship))
    } == {
        (people["Ana"].id, teams["Badgers"].id),
        (people["Ana"].id, teams["Gophers"].id),
        (people["Ben"].id, teams["Gophers"].id),
    }

    if not check_context:
        return
    from backend.core.ontology.branch_scope import selected_branch_scope

    with selected_branch_scope(None):
        transaction_id = _pin_transaction(db_session, players, key="foreign-join-source")
    context = {
        "source_mapping": mapping,
        "source_datatable": players,
        "target_mappings": [(0, team_mapping)],
        "relationships": {0: config["relationship_mappings"][0]},
        "rows": SimpleNamespace(
            snapshot_token=f"transaction:{transaction_id}", count=2, columns=["player_id"]
        ),
    }
    assert join_match_context_fingerprint(db_session, **context)
    wrong_owner = {**config["relationship_mappings"][0], "target_project_id": str(project.id)}
    with pytest.raises(MappingValidationError, match="changed project"):
        join_match_context_fingerprint(db_session, **{**context, "relationships": {0: wrong_owner}})


def test_join_table_links_foreign_targets(
    db_session: Session, project: Project, league, monkeypatch
):
    _assert_join_table_links_foreign_targets(
        db_session, project, league, monkeypatch, check_context=True
    )


def test_join_table_reads_foreign_owner_main_from_a_branch(
    db_session: Session, project: Project, league, monkeypatch
):
    from backend.core.ontology.branch_scope import selected_branch_scope
    from backend.tests.support.branch_main_writes import new_branch

    branch = new_branch(db_session, project)
    with selected_branch_scope(branch.id):
        _assert_join_table_links_foreign_targets(
            db_session, project, league, monkeypatch, check_context=True
        )


def test_aggregate_mapping_uses_a_foreign_join_target(
    db_session: Session, project: Project, league, monkeypatch
):
    _assert_join_table_links_foreign_targets(
        db_session,
        project,
        league,
        monkeypatch,
        check_context=False,
        aggregation="aggregate_per_identity",
    )
