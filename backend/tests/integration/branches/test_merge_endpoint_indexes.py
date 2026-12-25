"""An entity merge finds the retired entity's rows through endpoint indexes.

Accepting a duplicate re-points relationship contributions and graph-revision
memberships by entity id. Without these indexes each merge scanned the whole
contributions table (39s of a 48s review merge in production).
"""

from __future__ import annotations

import uuid

import pytest
from sqlalchemy import text
from sqlmodel import Session

pytestmark = pytest.mark.integration


def _plan(session: Session, sql: str) -> str:
    session.execute(text("SET LOCAL enable_seqscan = off"))
    rows = session.execute(text(f"EXPLAIN {sql}"), {"ids": [uuid.uuid4()]}).scalars().all()
    return "\n".join(rows)


def test_contribution_endpoints_are_indexed(db_session: Session) -> None:
    plan = _plan(
        db_session,
        "SELECT id FROM ontology_relationship_contributions "
        "WHERE from_entity_id = ANY(CAST(:ids AS uuid[])) "
        "OR to_entity_id = ANY(CAST(:ids AS uuid[]))",
    )
    assert "ix_ontology_relationship_contrib_from_entity" in plan
    assert "ix_ontology_relationship_contrib_to_entity" in plan


def test_revision_membership_member_is_indexed(db_session: Session) -> None:
    plan = _plan(
        db_session,
        "SELECT id FROM entity_graph_revision_memberships "
        "WHERE member_entity_id = ANY(CAST(:ids AS uuid[]))",
    )
    assert "ix_entity_graph_revision_memberships_member_entity" in plan
