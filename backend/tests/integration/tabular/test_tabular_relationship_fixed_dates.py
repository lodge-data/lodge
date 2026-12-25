"""A relationship mapping's fixed valid-from date dates every link it makes.

The motivating failure (Nov 1 2026): an athletics roster has no date column,
so an agent patched 57 membership links one by one to start on August 1. The
mapping now declares ``valid_from_date`` once and every materialized link,
through both the per-row and the compiled bundle paths, carries it, including
after the mapping is materialized again.
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

import pytest
from sqlalchemy import text
from sqlmodel import Session

import backend.modules.ontology.tabular_mapping as tabular_mapping_service
from backend.models.projects.projects import Project
from backend.modules.ontology.tabular_mapping import materialize_tabular_ontology_mapping
from backend.modules.ontology.tabular_mapping.common import MappingValidationError
from backend.modules.ontology.tabular_mapping.materialization.batching import (
    MaterializedRowBatchWriter,
)
from backend.modules.ontology.tabular_mapping.service import create_manual_tabular_mapping
from backend.tests.integration.tabular.tabular_ontology_materialization_helpers import *  # noqa: F403
from backend.tests.integration.tabular.test_tabular_time_series_relationships import (
    _install_native_sql_helpers,  # noqa: F401
)
from backend.tests.support.row_stream_helpers import fake_arrow_open_row_stream_by_table

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("acting_admin")]

AUGUST_FIRST = datetime(2025, 8, 1, tzinfo=timezone.utc)
TEAM_ROWS = [{"team_id": "wbb", "label": "Women's Basketball"}]
ROSTER_ROWS = [
    {"athlete_id": "a1", "athlete_name": "Ana", "team_id": "wbb"},
    {"athlete_id": "a2", "athlete_name": "Bea", "team_id": "wbb"},
    {"athlete_id": "a3", "athlete_name": "Cal", "team_id": "wbb"},
]


@pytest.fixture(autouse=True)
def _synthetic_sources_skip_cache(monkeypatch: pytest.MonkeyPatch) -> None:
    # These cases supply row streams without a committed source transaction.
    monkeypatch.setattr(MaterializedRowBatchWriter, "build_time_series_cache", lambda self: None)


def _roster_world(session: Session, project: Project, monkeypatch: pytest.MonkeyPatch):
    _seed_ontology(  # noqa: F405
        session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_types=["athlete", "team"],
        relationship_types=[("member_of", "athlete", "team")],
    )
    teams = _datatable(  # noqa: F405
        session,
        project,
        name="Teams",
        columns=_columns("team_id", "label"),  # noqa: F405
        pk_columns=["team_id"],
        row_count=len(TEAM_ROWS),
    )
    roster = _datatable(  # noqa: F405
        session,
        project,
        name="Roster",
        # No date column: the season start lives nowhere in the rows.
        columns=_columns("athlete_id", "athlete_name", "team_id"),  # noqa: F405
        pk_columns=["athlete_id"],
        row_count=len(ROSTER_ROWS),
    )
    monkeypatch.setattr(
        tabular_mapping_service,
        "open_row_stream",
        fake_arrow_open_row_stream_by_table({teams.id: TEAM_ROWS, roster.id: ROSTER_ROWS}),
    )
    teams_mapping = _mapping(  # noqa: F405
        session, teams, entity_type="team", identity_columns=["team_id"], name_column="label"
    )
    _materialize(session, project, teams_mapping, teams)
    return teams_mapping, roster


def _roster_config(teams_mapping: Any, **bounds: Any) -> dict[str, Any]:
    return {
        "entity_type": "athlete",
        "display_name": "Athlete",
        "identity_columns": ["athlete_id"],
        "name_column": "athlete_name",
        "property_mappings": [],
        "relationship_mappings": [
            {
                "relationship_type": "member_of",
                "source_columns": ["team_id"],
                "target_mapping_id": str(teams_mapping.id),
                "target_identity_columns": ["team_id"],
                **bounds,
            }
        ],
        "aggregation": "row_per_entity",
    }


def _create(session: Session, project: Project, roster: Any, config: dict[str, Any]):
    return create_manual_tabular_mapping(
        session,
        datatable=roster,
        project_id=project.id,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
        mapping_config=config,
        title="Roster mapping",
        proposed_by="agent",
    )


def _materialize(session: Session, project: Project, mapping: Any, table: Any) -> None:
    run = materialize_tabular_ontology_mapping(
        session,
        mapping=mapping,
        datatable=table,
        tenant_id=project.tenant_id,
        actor_id=project.owner_id,
    )
    session.commit()
    assert run.status == "completed", run.failures
    assert run.failed_row_count == 0, run.failures


def _member_of_windows(session: Session, project: Project) -> list[tuple[Any, Any]]:
    # The edges view unions physical edges with bundled observations.
    return [
        (row.valid_from, row.valid_to)
        for row in session.execute(
            text(
                "SELECT valid_from, valid_to FROM ontology_relationship_edges "
                "WHERE project_id = :project_id AND relationship_type = 'member_of'"
            ),
            {"project_id": project.id},
        ).all()
    ]


@pytest.mark.parametrize("ledger_mode", ["legacy", "bundled"])
def test_fixed_valid_from_dates_every_roster_link_and_survives_rematerialization(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    ledger_mode: str,
) -> None:
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode)
    teams_mapping, roster = _roster_world(db_session, project, monkeypatch)
    mapping = _create(
        db_session, project, roster, _roster_config(teams_mapping, valid_from_date="2025-08-01")
    )
    db_session.commit()

    _materialize(db_session, project, mapping, roster)
    assert _member_of_windows(db_session, project) == [(AUGUST_FIRST, None)] * 3

    _materialize(db_session, project, mapping, roster)
    assert _member_of_windows(db_session, project) == [(AUGUST_FIRST, None)] * 3
    # The date is the mapping's: it was never written into the source row.
    stored = db_session.get(type(mapping), mapping.id)
    assert stored is not None
    assert stored.mapping_config["relationship_mappings"][0]["valid_from_date"] == "2025-08-01"


@pytest.mark.parametrize("ledger_mode", ["legacy", "bundled"])
def test_adding_a_fixed_date_to_an_undated_mapping_dates_the_existing_links(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    ledger_mode: str,
) -> None:
    """The Nov 1 shape: links exist undated, then the mapping is re-authored."""
    monkeypatch.setenv("LODGE_TABULAR_RELATIONSHIP_LEDGER_MODE", ledger_mode)
    teams_mapping, roster = _roster_world(db_session, project, monkeypatch)
    undated = _create(db_session, project, roster, _roster_config(teams_mapping))
    db_session.commit()
    _materialize(db_session, project, undated, roster)
    assert _member_of_windows(db_session, project) == [(None, None)] * 3

    dated = _create(
        db_session, project, roster, _roster_config(teams_mapping, valid_from_date="2025-08-01")
    )
    db_session.commit()
    _materialize(db_session, project, dated, roster)
    assert _member_of_windows(db_session, project) == [(AUGUST_FIRST, None)] * 3


def test_mapping_refuses_a_column_and_a_fixed_date_for_one_bound(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    teams_mapping, roster = _roster_world(db_session, project, monkeypatch)
    config = _roster_config(
        teams_mapping, valid_from_column="athlete_name", valid_from_date="2025-08-01"
    )
    with pytest.raises(MappingValidationError, match="not both"):
        _create(db_session, project, roster, config)


def test_mapping_refuses_a_fixed_date_that_is_not_a_date(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    teams_mapping, roster = _roster_world(db_session, project, monkeypatch)
    with pytest.raises(MappingValidationError, match="valid_from_date"):
        _create(db_session, project, roster, _roster_config(teams_mapping, valid_from_date="Aug 1"))
