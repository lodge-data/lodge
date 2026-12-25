"""Fixtures and worker helpers for the opt-in roster-scale integration test."""

from __future__ import annotations

import uuid

from sqlalchemy import func
from sqlmodel import Session, select

from backend.core.runtime import Claimed, complete_run
from backend.models.knowledge.entities import EntityRelationship
from backend.models.knowledge.ontology_relationship_contributions import (
    OntologyRelationshipContribution,
)
from backend.models.knowledge.tabular_relationship_assertions import (
    TabularRelationshipAssertion,
)
from backend.models.tables.tabular_ontology import (
    EntityTabularContribution,
    TabularOntologyMaterializationRun,
)
from backend.modules.ontology.projection.async_runs import RUN_KIND, claim_materialization_run
from backend.modules.ontology.tabular_mapping.materialization.terminal_state import (
    MaterializationTerminalState,
)

SOURCE_ROW_COUNT = 175_746
TEAM_COUNT = 4_071
TIME_SERIES_PROPERTY_COUNT = 14


def assert_relationship_ledger_counts(
    session: Session,
    *,
    project_id: uuid.UUID,
    mapping_id: uuid.UUID,
    relationship_type: str,
    expected_relationships: int,
    expected_compact_assertions: int,
) -> None:
    edge_count = session.scalar(
        select(func.count(EntityRelationship.id)).where(
            EntityRelationship.project_id == project_id,
            EntityRelationship.relationship_type == relationship_type,
        )
    )
    compact_count = session.scalar(
        select(func.count(TabularRelationshipAssertion.assertion_id))
        .join(
            EntityTabularContribution,
            EntityTabularContribution.id
            == TabularRelationshipAssertion.entity_tabular_contribution_id,
        )
        .where(EntityTabularContribution.mapping_id == mapping_id)
    )
    generic_count = session.scalar(
        select(func.count(OntologyRelationshipContribution.id)).where(
            OntologyRelationshipContribution.project_id == project_id,
            OntologyRelationshipContribution.relationship_type == relationship_type,
        )
    )
    assert edge_count == expected_relationships
    assert generic_count == expected_relationships
    assert compact_count == expected_compact_assertions


def claim_run(
    db_session: Session, session_factory, run_id: uuid.UUID
) -> tuple[TabularOntologyMaterializationRun, uuid.UUID]:
    with session_factory() as claim_session:
        claim = claim_materialization_run(claim_session, run_id=run_id)
        claim_session.commit()
    assert isinstance(claim, Claimed)
    db_session.expire_all()
    run = db_session.get(TabularOntologyMaterializationRun, run_id)
    assert run is not None
    return run, claim.lease_token


def complete_claimed_run(
    session: Session,
    run: TabularOntologyMaterializationRun,
    lease_token: uuid.UUID,
    terminal_state: MaterializationTerminalState,
) -> TabularOntologyMaterializationRun:
    status, error = terminal_state.require()
    assert error is None
    complete_run(
        session,
        RUN_KIND,
        run.id,
        lease_token=lease_token,
        status=status,
        values={
            "stage": status,
            "rows_processed": run.row_count,
            "rows_total": run.row_count,
            "error": None,
        },
    )
    session.commit()
    session.expire_all()
    completed = session.get(TabularOntologyMaterializationRun, run.id)
    assert completed is not None
    return completed


def roster_rows() -> list[dict[str, str]]:
    rows: list[dict[str, str]] = []
    for index in range(SOURCE_ROW_COUNT):
        team_index = index % TEAM_COUNT
        season_index = (index // TEAM_COUNT) % 47
        rows.append({
            "team_identity_key": (
                f"TEAM-{team_index:05d}|{'Men' if team_index % 2 == 0 else 'Women'}"
            ),
            "team_name": f"Team {team_index:05d}",
            "roster_year": str(1980 + season_index),
            "coach": f"Coach {(team_index * 2 + season_index // 10) % 8_500:05d}",
            **{
                f"metric_{i:02d}": str(team_index + season_index + i)
                for i in range(TIME_SERIES_PROPERTY_COUNT)
            },
        })
    return rows
