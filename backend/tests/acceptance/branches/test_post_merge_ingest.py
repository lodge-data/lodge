"""After a merge, ingest on Main behaves as if the data had always been on Main.

Every check runs twice: on the merged season scenario (``branch``) and on a
control that built the same Players mapping directly on Main (``main``). Both
must give the same answer, so a merged mapping is indistinguishable from a
native one:

- an unchanged source is current (the next run reuses the last one: skipped);
- a changed source is incremental from the last certified run, never a full
  rebuild;
- the re-ingest leaves no duplicate entity, contribution or bundle, and Main's
  reads show the new rows.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session

from backend.core.ontology.branch_visibility import main_owned_sql
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.projection.async_runs import enqueue_materialization_run
from backend.modules.ontology.tabular_mapping.materialization.freshness import (
    project_active_mapping_materialization_freshness,
)
from backend.tests.acceptance.branches import scenario as fixture_scenario
from backend.tests.acceptance.branches.season_ingest import (
    add_mapping,
    players_mapping_config,
    run_materialization,
)
from backend.tests.acceptance.branches.views import WINDOW

NEW_PLAYER = ("p7", "Eve Hart", "t3", "center")


@pytest.fixture(params=["branch", "main"])
def ingested(request: pytest.FixtureRequest, db_session: Session) -> dict[str, Any]:
    """The Players mapping and its last run, merged from a branch or built on Main."""

    if request.param == "branch":
        scenario = request.getfixturevalue("merged")
        run_id = scenario.branch_run_id
    else:
        scenario = request.getfixturevalue("main_state")
        mapping = add_mapping(
            db_session, scenario.box_table, players_mapping_config(scenario), branch_id=None
        )
        scenario.players_mapping_id = mapping.id
        run_id = run_materialization(db_session, scenario.project, mapping, scenario.box_table).id
        scenario.players = fixture_scenario.entity_ids(db_session, scenario.project, "player")
    db_session.expire_all()
    mapping = db_session.get(TabularOntologyMapping, scenario.players_mapping_id)
    assert mapping is not None and mapping.project_branch_id is None
    return {"scenario": scenario, "mapping": mapping, "run_id": run_id, "origin": request.param}


def test_ingest_after_merge_is_as_if_on_main(
    ingested: dict[str, Any], db_session: Session, admin_client: TestClient, subtests: Any
) -> None:
    # Unchanged first: it leaves the state as it found it.
    with subtests.test(msg="an unchanged source is current"):
        _unchanged_source_is_current(ingested, db_session)
    with subtests.test(msg="a changed source is incremental, without duplicates"):
        _changed_source_is_incremental_without_duplicates(ingested, db_session, admin_client)


def _unchanged_source_is_current(ingested: dict[str, Any], db_session: Session) -> None:
    scenario, mapping = ingested["scenario"], ingested["mapping"]
    run = enqueue_materialization_run(
        db_session,
        mapping=mapping,
        datatable=scenario.box_table,
        tenant_id=scenario.project.tenant_id,
        actor_id=None,
    )
    assert run.id == ingested["run_id"], "an unchanged source queued a new run"
    freshness = project_active_mapping_materialization_freshness(
        db_session, project=scenario.project
    )
    assert freshness["fresh_mappings"] == 2, freshness["details"]


def _changed_source_is_incremental_without_duplicates(
    ingested: dict[str, Any], db_session: Session, admin_client: TestClient
) -> None:
    scenario, mapping = ingested["scenario"], ingested["mapping"]
    appended = [
        fixture_scenario.box_row(fixture_scenario.PLAYERS[0], "2026-01-24", 30),
        fixture_scenario.box_row(NEW_PLAYER, "2026-01-24", 12),
    ]
    scenario.commit_source("append", appended, scenario.base_transaction)
    scenario.rows[scenario.box_table_id].extend(appended)
    db_session.commit()
    db_session.refresh(scenario.box_table)

    run = run_materialization(db_session, scenario.project, mapping, scenario.box_table)

    delta = run.execution_options["input_delta"]
    assert delta.get("baseline_run_id") == str(ingested["run_id"]), delta
    assert delta["selection_mode"] != "full", delta
    assert not _duplicates(db_session, scenario.project.id, mapping.id)
    project = str(scenario.project.id)
    page = admin_client.get(
        "/api/ontology/entities/page",
        params={"project_id": project, "entity_type": "player", "include_total": "true"},
    ).json()
    assert page["total"] == len(fixture_scenario.PLAYERS) + 1
    ada = scenario.players["Ada Lane"]
    points = admin_client.get(
        f"/api/ontology/entities/{ada}/timeseries/points",
        params={"project_id": project, **WINDOW},
    ).json()
    assert [point["value"] for point in points["points"]] == [10.0, 11.0, 30.0]
    ducks = admin_client.get(
        f"/api/ontology/entities/{scenario.teams['Ducks']}/relationships",
        params={"project_id": project},
    ).json()
    assert sorted(row["entity_name"] for row in ducks["relationships"]) == [
        "Dee Moss",
        "Eve Hart",
    ]


def _duplicates(session: Session, project_id: uuid.UUID, mapping_id: uuid.UUID) -> list[str]:
    """Natural keys that more than one Main-visible row holds."""

    checks = {
        "entities by identity": (
            "SELECT e.properties->'_tabular'->'identity'->>'player_id' AS key, count(*) "
            "FROM entities e WHERE e.project_id = :project AND e.entity_type = 'player' "
            f"AND e.archived_at IS NULL AND {main_owned_sql('e', table='entities')} "
            "GROUP BY 1 HAVING count(*) > 1"
        ),
        "contributions by source row": (
            "SELECT c.row_key || ':' || coalesce(c.relationship_key, '') AS key, count(*) "
            "FROM entity_tabular_contributions c WHERE c.mapping_id = :mapping "
            "AND c.review_status = 'accepted' "
            f"AND {main_owned_sql('c', table='entity_tabular_contributions')} "
            "GROUP BY 1 HAVING count(*) > 1"
        ),
        "bundles by source row and chunk": (
            "SELECT b.row_key || ':' || b.chunk_ordinal AS key, count(*) "
            "FROM tabular_relationship_bundles b WHERE b.mapping_id = :mapping "
            f"AND {main_owned_sql('b', table='tabular_relationship_bundles')} "
            "GROUP BY 1 HAVING count(*) > 1"
        ),
        "time-series sources by entity": (
            "SELECT s.entity_id::text || ':' || s.definition_fingerprint AS key, count(*) "
            "FROM entity_timeseries_source_refs s WHERE s.mapping_id = :mapping "
            f"AND {main_owned_sql('s', table='entity_timeseries_source_refs')} "
            "GROUP BY 1 HAVING count(*) > 1"
        ),
    }
    found = []
    for name, sql in checks.items():
        rows = session.execute(text(sql), {"project": project_id, "mapping": mapping_id}).all()
        found.extend(f"{name}: {key} x{count}" for key, count in rows)
    return found
