"""Integration tests for :class:`NetworkMappingControlTool`.

Use the Postgres testcontainer from ``conftest.py`` because the tool
writes through the service layer which inserts rows into
``network_mappings`` and validates columns against ``data_tables``.
"""

from __future__ import annotations

import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.agent.network_mapping.tools import NetworkMappingControlTool
from backend.core.db import session as db_session_module
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network_mappings import NetworkMapping

pytestmark = pytest.mark.integration


# ---------------------------------------------------------------------------
# Fixtures
# ---------------------------------------------------------------------------


@pytest.fixture(autouse=True)
def metering_session(monkeypatch, session_factory):
    monkeypatch.setattr(db_session_module, "_session_factory", session_factory)


@pytest.fixture
def node_table(db_session: Session, project: Project) -> DataTable:
    df = pd.DataFrame(
        {
            "person_id": [1, 2, 3],
            "name": ["Alice", "Bob", "Carol"],
            "dept": ["eng", "eng", "ops"],
        }
    )
    return create_table_from_dataframe(
        db_session,
        project.id,
        "People",
        df,
        source_filename="people.csv",
    )


@pytest.fixture
def edge_table(db_session: Session, project: Project) -> DataTable:
    df = pd.DataFrame(
        {
            "src": [1, 2],
            "dst": [2, 3],
            "weight": [10, 5],
        }
    )
    return create_table_from_dataframe(
        db_session,
        project.id,
        "Collaborations",
        df,
        source_filename="edges.csv",
    )


@pytest.fixture
def other_project_node_table(db_session: Session, admin_user: User) -> DataTable:
    """A node DataTable in a *different* project for cross-project tests."""
    other = Project(
        id=uuid.uuid4(),
        name="Other Project",
        owner_id=admin_user.id,
    )
    db_session.add(other)
    db_session.commit()
    df = pd.DataFrame({"pid": [1, 2], "label": ["x", "y"]})
    return create_table_from_dataframe(
        db_session, other.id, "OtherPeople", df, source_filename="other_people.csv"
    )


def _tool(session_factory, project: Project) -> NetworkMappingControlTool:
    return NetworkMappingControlTool(session_factory, project.id)


def _valid_upsert_inputs(node: DataTable, edge: DataTable) -> dict:
    return {
        "action": "upsert_mapping",
        "display_name": "Team network",
        "node_table_id": str(node.id),
        "edge_table_id": str(edge.id),
        "node_id_col": "person_id",
        "node_label_col": "name",
        "edge_source_col": "src",
        "edge_target_col": "dst",
        "edge_weight_col": "weight",
        "filters": [
            {"col": "dept", "type": "multi", "display_name": "Department"},
        ],
    }


# ---------------------------------------------------------------------------
# Upsert: create
# ---------------------------------------------------------------------------


class TestUpsertCreate:
    def test_creates_mapping_with_valid_inputs(
        self,
        session_factory,
        project: Project,
        node_table: DataTable,
        edge_table: DataTable,
        db_session: Session,
    ) -> None:
        tool = _tool(session_factory, project)
        result = tool._execute_sync(_valid_upsert_inputs(node_table, edge_table))

        assert "error" not in result, result
        assert result["render_hint"] == "workspace_command"
        assert result["display_name"] == "Team network"
        assert result["command"]["open_workspace"] == "network"
        assert result["command"]["source"] == "mapping"
        mapping_id = uuid.UUID(result["mapping_id"])
        assert result["command"]["mapping_id"] == str(mapping_id)

        mapping = db_session.get(NetworkMapping, mapping_id)
        assert mapping is not None
        assert mapping.project_id == project.id
        assert mapping.node_id_col == "person_id"
        assert len(mapping.filters) == 1

    def test_rejects_column_not_on_referenced_table(
        self,
        session_factory,
        project: Project,
        node_table: DataTable,
        edge_table: DataTable,
    ) -> None:
        tool = _tool(session_factory, project)
        inputs = _valid_upsert_inputs(node_table, edge_table)
        inputs["node_id_col"] = "does_not_exist"
        result = tool._execute_sync(inputs)

        assert "error" in result
        assert "does_not_exist" in result["error"]

    def test_rejects_missing_required_field(
        self,
        session_factory,
        project: Project,
        node_table: DataTable,
        edge_table: DataTable,
    ) -> None:
        tool = _tool(session_factory, project)
        inputs = _valid_upsert_inputs(node_table, edge_table)
        del inputs["node_id_col"]
        result = tool._execute_sync(inputs)

        assert "error" in result
        assert "node_id_col" in result["error"]


# ---------------------------------------------------------------------------
# Upsert: update
# ---------------------------------------------------------------------------


class TestUpsertUpdate:
    def test_updates_existing_mapping_when_mapping_id_provided(
        self,
        session_factory,
        project: Project,
        node_table: DataTable,
        edge_table: DataTable,
        db_session: Session,
    ) -> None:
        tool = _tool(session_factory, project)
        created = tool._execute_sync(_valid_upsert_inputs(node_table, edge_table))
        mapping_id = created["mapping_id"]

        result = tool._execute_sync(
            {
                "action": "upsert_mapping",
                "mapping_id": mapping_id,
                "display_name": "Renamed network",
            }
        )

        assert "error" not in result, result
        assert result["display_name"] == "Renamed network"
        db_session.expire_all()
        mapping = db_session.get(NetworkMapping, uuid.UUID(mapping_id))
        assert mapping is not None
        assert mapping.display_name == "Renamed network"
        # Unmodified fields are preserved.
        assert mapping.node_id_col == "person_id"

    def test_update_rejects_bad_column(
        self,
        session_factory,
        project: Project,
        node_table: DataTable,
        edge_table: DataTable,
    ) -> None:
        tool = _tool(session_factory, project)
        created = tool._execute_sync(_valid_upsert_inputs(node_table, edge_table))
        mapping_id = created["mapping_id"]

        result = tool._execute_sync(
            {
                "action": "upsert_mapping",
                "mapping_id": mapping_id,
                "node_id_col": "nope",
            }
        )

        assert "error" in result
        assert "nope" in result["error"]


# ---------------------------------------------------------------------------
# set_filters
# ---------------------------------------------------------------------------


class TestSetFilters:
    def test_replaces_filter_catalog(
        self,
        session_factory,
        project: Project,
        node_table: DataTable,
        edge_table: DataTable,
        db_session: Session,
    ) -> None:
        tool = _tool(session_factory, project)
        created = tool._execute_sync(_valid_upsert_inputs(node_table, edge_table))
        mapping_id = created["mapping_id"]

        result = tool._execute_sync(
            {
                "action": "set_filters",
                "mapping_id": mapping_id,
                "filters": [
                    {"col": "dept", "type": "multi", "display_name": "Dept"},
                    {"col": "weight", "type": "range", "display_name": "Weight"},
                ],
            }
        )

        assert "error" not in result, result
        assert result["command"]["filters_updated"] is True
        assert len(result["filters"]) == 2
        db_session.expire_all()
        mapping = db_session.get(NetworkMapping, uuid.UUID(mapping_id))
        assert mapping is not None
        assert len(mapping.filters) == 2

    def test_rejects_filter_column_not_in_tables(
        self,
        session_factory,
        project: Project,
        node_table: DataTable,
        edge_table: DataTable,
    ) -> None:
        tool = _tool(session_factory, project)
        created = tool._execute_sync(_valid_upsert_inputs(node_table, edge_table))
        mapping_id = created["mapping_id"]

        result = tool._execute_sync(
            {
                "action": "set_filters",
                "mapping_id": mapping_id,
                "filters": [
                    {"col": "bogus", "type": "multi", "display_name": "X"},
                ],
            }
        )

        assert "error" in result
        assert "bogus" in result["error"]


# ---------------------------------------------------------------------------
# Cross-project safety
# ---------------------------------------------------------------------------


class TestCrossProject:
    def test_cannot_update_other_project_mapping(
        self,
        session_factory,
        project: Project,
        node_table: DataTable,
        edge_table: DataTable,
        other_project_node_table: DataTable,
        db_session: Session,
    ) -> None:
        # Mapping owned by the "other" project.
        foreign = NetworkMapping(
            project_id=other_project_node_table.project_id,
            display_name="Foreign mapping",
            node_table_id=other_project_node_table.id,
            node_id_col="pid",
            edge_source_col="pid",
            edge_target_col="pid",
            filters=[],
        )
        db_session.add(foreign)
        db_session.commit()
        db_session.refresh(foreign)

        tool = _tool(session_factory, project)
        result = tool._execute_sync(
            {
                "action": "upsert_mapping",
                "mapping_id": str(foreign.id),
                "display_name": "Hijacked",
            }
        )
        assert result.get("error") == "mapping_not_found"

        db_session.expire_all()
        after = db_session.get(NetworkMapping, foreign.id)
        assert after is not None
        assert after.display_name == "Foreign mapping"

    def test_set_filters_on_other_project_mapping_blocked(
        self,
        session_factory,
        project: Project,
        other_project_node_table: DataTable,
        db_session: Session,
    ) -> None:
        foreign = NetworkMapping(
            project_id=other_project_node_table.project_id,
            display_name="Foreign mapping",
            node_table_id=other_project_node_table.id,
            node_id_col="pid",
            edge_source_col="pid",
            edge_target_col="pid",
            filters=[],
        )
        db_session.add(foreign)
        db_session.commit()

        tool = _tool(session_factory, project)
        result = tool._execute_sync(
            {
                "action": "set_filters",
                "mapping_id": str(foreign.id),
                "filters": [],
            }
        )
        assert result.get("error") == "mapping_not_found"


# ---------------------------------------------------------------------------
# Schema + dispatch
# ---------------------------------------------------------------------------


class TestSchemaAndDispatch:
    def test_tool_name(self, session_factory, project: Project) -> None:
        assert _tool(session_factory, project).name() == "network_mapping_control"

    def test_schema_lists_both_actions(self, session_factory, project: Project) -> None:
        schema = _tool(session_factory, project).schema()
        actions = schema["parameters"]["properties"]["action"]["enum"]
        assert set(actions) == {"upsert_mapping", "set_filters"}

    def test_unknown_action_returns_error(self, session_factory, project: Project) -> None:
        result = _tool(session_factory, project)._execute_sync({"action": "publish"})
        assert "error" in result
        assert "Unsupported action" in result["error"]
