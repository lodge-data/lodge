"""Coverage for the unified read-only project SQL agent tool."""

from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.agent.loop.tool_result_helpers import _tool_result_has_evidence
from backend.core.agent.project_sql_query_tool import (
    ENTITY_RELATIONS,
)
from backend.models.projects.projects import Project
from backend.tests.core.agent.test_project_sql_query_tool import _operational_fact, _tool
from backend.tests.support.project_sql_graph import graph_fixture as _graph_fixture

pytestmark = pytest.mark.integration


def test_an_ontology_aggregate_returns_its_rows_and_declares_no_citation(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """A count(*) GROUP BY over the ontology relations selects no id, so there
    is no asset to cite. The loop withholds uncited evidence, which made every
    such aggregate impossible -- including the ones this tool's own description
    tells the agent to write. The result stands, declared uncitable."""
    _operational_fact(db_session, project, loss_ratio="1.10")
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "sql": (
                "SELECT entity_type, count(*) AS n FROM ontology_entities GROUP BY entity_type"
            ),
        }
    )

    assert "error" not in result, result
    assert result["rows"] == [{"entity_type": "exposure_fact", "n": 1}]
    assert result["source_refs"] == []
    assert "no id column" in (tool.uncitable_reason(result) or "")
    # The rows are still evidence, so without the declaration the loop replaces
    # this payload with a non-retryable citation error.
    assert _tool_result_has_evidence(result) is True


def test_an_empty_ontology_result_declares_nothing(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """No rows is already allowed through uncited; it must not pick up a
    declaration it does not need."""
    _operational_fact(db_session, project, loss_ratio="1.10")
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "sql": "SELECT entity_id FROM ontology_entities WHERE label = 'nothing'",
        }
    )

    assert "error" not in result, result
    assert result["rows"] == []
    assert tool.uncitable_reason(result) is None


def test_a_graph_aggregate_still_cites_the_projection(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """Graph reads carry a projection citation regardless of the columns
    selected, so an aggregate over them is citeable and must not be declared."""
    _graph_fixture(db_session, project)
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {
            "action": "sql",
            "sql": "SELECT count(*) AS n FROM graph_nodes",
        }
    )

    assert "error" not in result, result
    assert tool.uncitable_reason(result) is None
    assert [ref["kind"] for ref in result["source_refs"]] == ["network_graph_projection"]


def test_every_citeable_column_is_declared_by_the_relation_that_carries_it(
    session_factory,
    project: Project,
) -> None:
    """The citeable map is derived from ENTITY_RELATIONS so a newly exposed id
    column cannot be silently uncitable -- which is what made every read of
    ontology_operation_runs fail the citation contract."""
    from backend.core.agent.project_sql_results import _CITEABLE_ID_COLUMNS

    declared = {
        column["name"]
        for spec in ENTITY_RELATIONS.values()
        for column in spec["columns"]
        if column["name"].endswith("_id") and column["type"] == "UUID"
    }

    assert declared - set(_CITEABLE_ID_COLUMNS) == {
        # Not an asset: these name a branch and an operation *type*, and citing
        # either as an entity would resolve to nothing.
        "project_branch_id",
        "operation_type_id",
        "managed_pipeline_run_id",
    }


def test_a_failing_ontology_query_reports_its_own_error(
    session_factory,
    db_session: Session,
    project: Project,
) -> None:
    """The failed statement aborts the transaction; the temp-view cleanup in
    ``finally`` then raised InFailedSqlTransaction and replaced the real error,
    so the model saw "current transaction is aborted" instead of what was wrong
    with its SQL."""
    _operational_fact(db_session, project, loss_ratio="1.10", premium_usd="2500000")
    tool = _tool(session_factory, project)

    result = tool._execute_sync(
        {"action": "sql", "scope": "graph", "sql": "SELECT no_such_column FROM ontology_entities"}
    )

    assert "error" in result
    assert "no_such_column" in result["error"]
    assert "InFailedSqlTransaction" not in result["error"]

    # The tool is usable again straight after.
    again = tool._execute_sync(
        {"action": "sql", "scope": "graph", "sql": "SELECT entity_id FROM ontology_entities"}
    )
    assert "error" not in again, again
    assert again["row_count"] == 1
