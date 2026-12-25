"""Coverage for the unified read-only project SQL agent tool."""

from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.models.knowledge.entities import Entity
from backend.models.projects.projects import Project
from backend.tests.core.agent.test_project_sql_query_tool import _operational_fact, _tool


def _operation_type(session: Session, project: Project, name: str = "enrich"):
    from backend.models.knowledge.ontology_operations import (
        OntologyOperationTypeDefinition,
    )

    op_type = OntologyOperationTypeDefinition(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        name=name,
        display_name=name.title(),
        target_entity_type="exposure_fact",
    )
    session.add(op_type)
    session.commit()
    return op_type


pytestmark = pytest.mark.integration


def test_ontology_operation_runs_enumerate_stale_non_terminal_runs(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """The blocker this relation exists to clear.

    control_ontology_operation can cancel a run only by operation_run_id, and
    nothing else enumerated runs -- so a run stuck in a non-terminal status
    blocked its target's next operation with no way to discover the id needed
    to cancel it.
    """
    from backend.models.knowledge.ontology_operations import OntologyOperationRun

    fact = _operational_fact(db_session, project, loss_ratio="1.10")
    op_type = _operation_type(db_session, project)
    stale = OntologyOperationRun(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        operation_type_id=op_type.id,
        target_entity_id=fact.id,
        status="pending_approval",
    )
    done = OntologyOperationRun(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        operation_type_id=op_type.id,
        target_entity_id=fact.id,
        status="succeeded",
    )
    db_session.add(stale)
    db_session.add(done)
    db_session.commit()
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": (
                "SELECT operation_run_id, operation_type_name, target_label, status "
                "FROM ontology_operation_runs "
                "WHERE status NOT IN ('succeeded', 'failed', 'cancelled')"
            ),
        }
    )

    assert "error" not in result, result
    assert result["rows"] == [
        {
            "operation_run_id": str(stale.id),
            "operation_type_name": "enrich",
            "target_label": "Acme CU Exposure",
            "status": "pending_approval",
        }
    ]


def test_ontology_operation_runs_do_not_leak_across_projects(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    from backend.models.knowledge.ontology_operations import OntologyOperationRun

    fact = _operational_fact(db_session, project, loss_ratio="1.10")
    op_type = _operation_type(db_session, project)
    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other Project",
        description="isolation fixture",
        owner_id=project.owner_id,
    )
    db_session.add(other_project)
    db_session.commit()
    db_session.add(
        OntologyOperationRun(
            id=uuid.uuid4(),
            project_id=project.id,
            tenant_id=project.tenant_id,
            operation_type_id=op_type.id,
            target_entity_id=fact.id,
            status="approved",
        )
    )
    db_session.add(
        OntologyOperationRun(
            id=uuid.uuid4(),
            project_id=other_project.id,
            tenant_id=other_project.tenant_id,
            operation_type_id=op_type.id,
            target_entity_id=fact.id,
            status="approved",
        )
    )
    db_session.commit()
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": "SELECT count(*) AS n FROM ontology_operation_runs",
        }
    )

    assert "error" not in result, result
    assert result["rows"] == [{"n": 1}]


def test_entity_temp_views_do_not_shadow_their_source_tables_after_a_query(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """Two ontology relations share a name with the table they read, and
    pg_temp precedes public in search_path. While those views exist they
    shadow the real tables for anything else on the connection -- an ORM load
    then fails on columns the view does not carry (e.g. tenant_id). The views
    must not outlive the query that needed them."""
    from backend.models.knowledge.ontology_operations import OntologyOperationRun

    fact = _operational_fact(db_session, project, loss_ratio="1.10")
    op_type = _operation_type(db_session, project)
    run = OntologyOperationRun(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        operation_type_id=op_type.id,
        target_entity_id=fact.id,
        status="pending_approval",
    )
    db_session.add(run)
    db_session.commit()
    run_id = run.id
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": "SELECT operation_run_id FROM ontology_operation_runs",
        }
    )
    assert "error" not in result, result

    # Force a real round-trip: a cached identity-map hit would not touch the
    # database and so would pass even while the view was shadowing the table.
    db_session.expire_all()

    # The ORM must still resolve the real table, with the columns the view omits.
    reloaded = db_session.get(OntologyOperationRun, run_id)
    assert reloaded is not None
    assert reloaded.tenant_id == project.tenant_id
    assert reloaded.status == "pending_approval"


def test_ontology_operation_runs_joins_do_not_surface_other_projects_names(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """The run row belongs to this project; its joined type/target must too.

    Nothing in the schema stops a run from pointing at another project's
    operation type or target entity, and an unscoped join would then print that
    project's name/label. The run must still be listed -- losing it would make
    a stale run uncancellable -- so the joined columns go NULL instead.
    """
    from backend.models.knowledge.ontology_operations import (
        OntologyOperationRun,
        OntologyOperationTypeDefinition,
    )

    other_project = Project(
        id=uuid.uuid4(),
        tenant_id=project.tenant_id,
        name="Other Project",
        description="isolation fixture",
        owner_id=project.owner_id,
    )
    db_session.add(other_project)
    db_session.commit()
    foreign_type = OntologyOperationTypeDefinition(
        id=uuid.uuid4(),
        project_id=other_project.id,
        tenant_id=other_project.tenant_id,
        name="secret_other_project_operation",
        display_name="Secret",
        target_entity_type="exposure_fact",
    )
    foreign_entity = Entity(
        id=uuid.uuid4(),
        project_id=other_project.id,
        tenant_id=other_project.tenant_id,
        entity_type="exposure_fact",
        canonical_name="Secret Other Project Entity",
        mention_count=0,
        properties={},
    )
    db_session.add(foreign_type)
    db_session.add(foreign_entity)
    db_session.commit()
    run = OntologyOperationRun(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        operation_type_id=foreign_type.id,
        target_entity_id=foreign_entity.id,
        status="pending_approval",
    )
    db_session.add(run)
    db_session.commit()
    run_id = run.id
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "scope": "graph",
            "sql": (
                "SELECT operation_run_id, operation_type_name, target_label, status "
                "FROM ontology_operation_runs"
            ),
        }
    )

    assert "error" not in result, result
    assert result["rows"] == [
        {
            "operation_run_id": str(run_id),
            "operation_type_name": None,
            "target_label": None,
            "status": "pending_approval",
        }
    ]


@pytest.mark.parametrize(
    ("scope", "sql"),
    [
        ("tables", "SELECT label FROM ontology_entities ORDER BY label"),
        ("graph", "SELECT count(*) AS n FROM ontology_entities"),
    ],
)
def test_a_scope_left_over_from_a_catalog_call_does_not_block_the_sql(
    session_factory,
    db_session: Session,
    project: Project,
    scope: str,
    sql: str,
) -> None:
    """scope filters the catalog listing; it must not constrain execution.

    The agent inspects the catalog with a scope, then keeps that scope on the
    follow-up sql call. Routing already comes from the statement's own refs, so
    rejecting the mismatch withheld a query that was going to run correctly.
    """
    _operational_fact(db_session, project, loss_ratio="1.10")
    tool = _tool(session_factory, project)

    result = tool._execute_sync({"action": "sql", "scope": scope, "sql": sql})

    assert "error" not in result, result
    assert result["rows"]


def test_an_operation_run_read_cites_both_the_run_and_its_target(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """Enumerating stuck runs is what this relation exists for, and the loop
    drops any evidence a source-ref-required tool returns uncited. Neither id
    this relation carries was citeable -- it names its subject
    target_entity_id, not entity_id -- so that enumeration could never reach
    the agent. Each id must also cite the kind it actually names, or the
    citation resolves to nothing.
    """
    from backend.models.knowledge.ontology_operations import OntologyOperationRun

    fact = _operational_fact(db_session, project, loss_ratio="1.10")
    op_type = _operation_type(db_session, project)
    stale = OntologyOperationRun(
        id=uuid.uuid4(),
        project_id=project.id,
        tenant_id=project.tenant_id,
        operation_type_id=op_type.id,
        target_entity_id=fact.id,
        status="pending_approval",
    )
    db_session.add(stale)
    db_session.commit()
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "sql": (
                "SELECT operation_run_id, target_entity_id FROM ontology_operation_runs "
                "WHERE status = 'pending_approval'"
            ),
        }
    )

    assert "error" not in result, result
    assert tool.uncitable_reason(result) is None
    assert result["source_refs"] == [
        {
            "kind": "ontology_operation",
            "id": str(stale.id),
            "locator": None,
            "label": None,
            "edge_type": "cites",
        },
        {
            "kind": "entity",
            "id": str(fact.id),
            "locator": None,
            "label": None,
            "edge_type": "cites",
        },
    ]
