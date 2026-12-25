"""Coverage for the unified read-only project SQL agent tool."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.core.agent.test_project_sql_query_tool import _operational_fact, _tool

pytestmark = pytest.mark.integration


def test_ontology_object_states_expose_operational_state(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """Operational state is not an entity property -- it lives in its own table.

    Without this relation an agent could only learn an object's state by
    proposing an operation and reading the rejection, so a record stuck in a
    terminal state was invisible until it blocked work.
    """
    from backend.models.knowledge.ontology_operations import OntologyObjectState

    fact = _operational_fact(db_session, project, loss_ratio="1.10")
    db_session.add(
        OntologyObjectState(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_id=fact.id,
            entity_type="exposure_fact",
            state="enriched",
        )
    )
    db_session.commit()
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": (
                "SELECT entity_id, label, entity_type, state "
                "FROM ontology_object_states WHERE entity_type = 'exposure_fact'"
            ),
        }
    )

    assert "error" not in result, result
    assert result["rows"] == [
        {
            "entity_id": str(fact.id),
            "label": "Acme CU Exposure",
            "entity_type": "exposure_fact",
            "state": "enriched",
        }
    ]


def test_ontology_object_states_join_entities_to_find_actionable_records(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """The question the relation exists to answer: which records are still
    actionable, and which are stuck in a state an operation will refuse."""
    from backend.models.knowledge.ontology_operations import OntologyObjectState

    fact = _operational_fact(db_session, project, loss_ratio="1.10")
    stuck = Entity(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        entity_type="exposure_fact",
        canonical_name="Stuck CU Exposure",
        mention_count=0,
        properties={},
    )
    db_session.add(stuck)
    db_session.commit()
    for entity_id, state in ((fact.id, "pending"), (stuck.id, "enriched")):
        db_session.add(
            OntologyObjectState(
                id=uuid.uuid4(),
                project_id=project.id,
                tenant_id=project.tenant_id,
                entity_id=entity_id,
                entity_type="exposure_fact",
                state=state,
            )
        )
    db_session.commit()
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": (
                "SELECT s.state, count(*) AS n FROM ontology_object_states s "
                "JOIN ontology_entities e ON e.entity_id = s.entity_id "
                "WHERE s.entity_type = 'exposure_fact' GROUP BY 1 ORDER BY 1"
            ),
        }
    )

    assert "error" not in result, result
    assert result["rows"] == [{"state": "enriched", "n": 1}, {"state": "pending", "n": 1}]


def test_ontology_object_states_do_not_leak_across_projects(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """The relation is project-scoped like its siblings. A newly exposed table
    is only safe if another project's operational state is unreachable through
    it, so assert that rather than assume the view's WHERE clause."""
    from backend.models.knowledge.ontology_operations import OntologyObjectState

    mine = _operational_fact(db_session, project, loss_ratio="1.10")
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other Project",
        description="isolation fixture",
        owner_id=project.owner_id,
    )
    db_session.add(other_project)
    db_session.commit()
    theirs = Entity(
        id=uuid.uuid4(),
        project_id=other_project.id,
        tenant_id=other_project.tenant_id,
        entity_type="exposure_fact",
        canonical_name="Other Project Exposure",
        mention_count=0,
        properties={},
    )
    db_session.add(theirs)
    db_session.commit()
    for pid, entity_id, state in (
        (project.id, mine.id, "pending"),
        (other_project.id, theirs.id, "enriched"),
    ):
        db_session.add(
            OntologyObjectState(
                id=uuid.uuid4(),
                project_id=pid,
                tenant_id=project.tenant_id,
                entity_id=entity_id,
                entity_type="exposure_fact",
                state=state,
            )
        )
    db_session.commit()
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": "SELECT label, state FROM ontology_object_states ORDER BY label",
        }
    )

    assert "error" not in result, result
    assert result["rows"] == [{"label": "Acme CU Exposure", "state": "pending"}]
