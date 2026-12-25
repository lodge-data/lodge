"""Tests for :class:`QueryNetworkMappingTool`.

Covers every action in the minimum-surface spec plus per-user
visibility rules (org + personal).
"""

from __future__ import annotations

import asyncio
import uuid

import pandas as pd
import pytest
from sqlmodel import Session

from backend.core.agent.network_mapping.query_tool import QueryNetworkMappingTool
from backend.core.auth.base import AuthUser
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.publishing.service import publish
from backend.core.tables.ingestion.core import create_table_from_dataframe
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.tables.data_tables import DataTable
from backend.models.workspaces.network_mappings import NetworkMapping

pytestmark = pytest.mark.integration


def _publish_as(user: User, project: Project, session: Session, **kwargs):
    """Publish as the route does: as the person, on a session stamped with them.

    A mapping-backed snapshot exports its tables' rows, admitted per person.
    """
    actor = AuthUser(
        user_id=str(user.id),
        email=user.email,
        display_name=user.display_name or user.email,
        is_admin=user.is_admin,
        tenant_id=project.tenant_id,
    )
    session.commit()
    with tenant_scope(project.tenant_id), principal_scope(AccessPrincipal("user", str(user.id))):
        return publish(session, project_id=project.id, user_id=user.id, actor=actor, **kwargs)


def _seed_tables(session: Session, project: Project) -> tuple[DataTable, DataTable]:
    node_df = pd.DataFrame(
        {
            "person_id": [1, 2, 3, 4],
            "name": ["Alice", "Bob", "Carol", "Dan"],
            "dept": ["eng", "eng", "ops", "ops"],
            "salary": [100, 120, 90, 110],
        }
    )
    edge_df = pd.DataFrame(
        {
            "src": [1, 1, 2, 3],
            "dst": [2, 3, 3, 4],
            "w": [5, 2, 7, 1],
        }
    )
    node_dt = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="nodes",
        df=node_df,
        source_filename="nodes.csv",
    )
    edge_dt = create_table_from_dataframe(
        session=session,
        project_id=project.id,
        display_name="edges",
        df=edge_df,
        source_filename="edges.csv",
    )
    return node_dt, edge_dt


def _seed_mapping(
    session: Session,
    project: Project,
    node_dt: DataTable,
    edge_dt: DataTable,
    display_name: str = "Team network",
) -> NetworkMapping:
    mapping = NetworkMapping(
        id=uuid.uuid4(),
        project_id=project.id,
        display_name=display_name,
        node_table_id=node_dt.id,
        edge_table_id=edge_dt.id,
        node_id_col="person_id",
        node_label_col="name",
        edge_source_col="src",
        edge_target_col="dst",
        edge_weight_col="w",
        filters=[
            {"col": "dept", "type": "multi", "display_name": "Department"},
            {"col": "salary", "type": "range", "display_name": "Salary"},
        ],
    )
    session.add(mapping)
    session.commit()
    session.refresh(mapping)
    return mapping


def _run(tool: QueryNetworkMappingTool, payload: dict):
    return asyncio.run(tool.execute(payload))


# ---------------------------------------------------------------------------
# list_mappings
# ---------------------------------------------------------------------------


class TestListMappings:
    def test_list_returns_drafts_and_publications(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        node_dt, edge_dt = _seed_tables(db_session, project)
        mapping = _seed_mapping(db_session, project, node_dt, edge_dt)
        _publish_as(
            admin_user,
            project,
            db_session,
            source_type="network",
            source_id=mapping.id,
            visibility="org",
            label="Round 1",
        )
        db_session.commit()

        tool = QueryNetworkMappingTool(session_factory, project.id, admin_user.id)
        result = _run(tool, {"action": "list_mappings"})

        kinds = {m["kind"] for m in result["mappings"]}
        assert kinds == {"live", "publication"}
        live_names = {m["display_name"] for m in result["mappings"] if m["kind"] == "live"}
        assert "Team network" in live_names

    def test_personal_publications_are_scoped_to_publisher(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
        normal_user: User,
    ) -> None:
        node_dt, edge_dt = _seed_tables(db_session, project)
        mapping = _seed_mapping(db_session, project, node_dt, edge_dt)
        _publish_as(
            admin_user,
            project,
            db_session,
            source_type="network",
            source_id=mapping.id,
            visibility="personal",
            label="Admin draft",
        )
        db_session.commit()

        # ``list_mappings`` also returns the live draft, so compare
        # publications only -- draft visibility is a separate concern.
        def _publications(result: dict) -> list[dict]:
            return [m for m in result["mappings"] if m["kind"] == "publication"]

        other_tool = QueryNetworkMappingTool(session_factory, project.id, normal_user.id)
        assert _publications(_run(other_tool, {"action": "list_mappings"})) == []

        owner_tool = QueryNetworkMappingTool(session_factory, project.id, admin_user.id)
        owner_publications = _publications(_run(owner_tool, {"action": "list_mappings"}))
        assert len(owner_publications) == 1
        assert owner_publications[0]["label"] == "Admin draft"


# ---------------------------------------------------------------------------
# Draft actions
# ---------------------------------------------------------------------------


class TestDraftActions:
    def test_get_mapping_summary_for_draft(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        node_dt, edge_dt = _seed_tables(db_session, project)
        mapping = _seed_mapping(db_session, project, node_dt, edge_dt)

        tool = QueryNetworkMappingTool(session_factory, project.id, admin_user.id)
        result = _run(
            tool,
            {
                "action": "get_mapping_summary",
                "mapping_id": str(mapping.id),
                "kind": "live",
            },
        )
        assert result["kind"] == "live"
        assert result["display_name"] == "Team network"
        assert result["bindings"]["node_id_col"] == "person_id"
        assert len(result["filters"]) == 2

    def test_list_filters_for_draft(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        node_dt, edge_dt = _seed_tables(db_session, project)
        mapping = _seed_mapping(db_session, project, node_dt, edge_dt)

        tool = QueryNetworkMappingTool(session_factory, project.id, admin_user.id)
        result = _run(
            tool,
            {
                "action": "list_filters",
                "mapping_id": str(mapping.id),
            },
        )
        assert {f["col"] for f in result["filters"]} == {"dept", "salary"}

    def test_get_facets_for_draft(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        node_dt, edge_dt = _seed_tables(db_session, project)
        mapping = _seed_mapping(db_session, project, node_dt, edge_dt)

        tool = QueryNetworkMappingTool(session_factory, project.id, admin_user.id)
        result = _run(
            tool,
            {"action": "get_facets", "mapping_id": str(mapping.id)},
        )
        assert result["facets"]["dept"]["type"] == "multi"
        assert sorted(result["facets"]["dept"]["values"]) == ["eng", "ops"]
        assert result["facets"]["salary"]["type"] == "range"

    def test_query_graph_on_draft_applies_filters(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        node_dt, edge_dt = _seed_tables(db_session, project)
        mapping = _seed_mapping(db_session, project, node_dt, edge_dt)

        tool = QueryNetworkMappingTool(session_factory, project.id, admin_user.id)
        result = _run(
            tool,
            {
                "action": "query_graph",
                "mapping_id": str(mapping.id),
                "kind": "live",
                "filters": {"dept": ["eng"]},
            },
        )
        assert result["stats"]["node_count"] == 2
        assert {n["id"] for n in result["nodes"]} == {1, 2}
        assert result["stats"]["edge_count"] == 1


# ---------------------------------------------------------------------------
# Publication actions
# ---------------------------------------------------------------------------


class TestPublicationActions:
    def _publish(self, session: Session, project: Project, admin_user: User):
        node_dt, edge_dt = _seed_tables(session, project)
        mapping = _seed_mapping(session, project, node_dt, edge_dt)
        pub = _publish_as(
            admin_user,
            project,
            session,
            source_type="network",
            source_id=mapping.id,
            visibility="org",
            label="Round 1",
        )
        session.commit()
        return mapping, pub

    def test_get_facets_reads_from_payload(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        _, pub = self._publish(db_session, project, admin_user)

        tool = QueryNetworkMappingTool(session_factory, project.id, admin_user.id)
        result = _run(
            tool,
            {
                "action": "get_facets",
                "mapping_id": str(pub.id),
                "kind": "publication",
            },
        )
        assert result["facets"]["dept"]["type"] == "multi"
        assert sorted(result["facets"]["dept"]["values"]) == ["eng", "ops"]

    def test_query_graph_filters_frozen_payload(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        _, pub = self._publish(db_session, project, admin_user)

        tool = QueryNetworkMappingTool(session_factory, project.id, admin_user.id)
        result = _run(
            tool,
            {
                "action": "query_graph",
                "mapping_id": str(pub.id),
                "kind": "publication",
                "filters": {"dept": ["eng"]},
            },
        )
        assert result["stats"]["node_count"] == 2
        assert {n["id"] for n in result["nodes"]} == {1, 2}
        assert result["stats"]["edge_count"] == 1

    def test_draft_vs_publication_graph_match_under_same_state(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        mapping, pub = self._publish(db_session, project, admin_user)

        tool = QueryNetworkMappingTool(session_factory, project.id, admin_user.id)
        live = _run(
            tool,
            {
                "action": "query_graph",
                "mapping_id": str(mapping.id),
                "kind": "live",
                "filters": {"salary": {"min": 100}},
            },
        )
        snapshot = _run(
            tool,
            {
                "action": "query_graph",
                "mapping_id": str(pub.id),
                "kind": "publication",
                "filters": {"salary": {"min": 100}},
            },
        )
        assert live["stats"]["node_count"] == snapshot["stats"]["node_count"]
        assert {n["id"] for n in live["nodes"]} == {n["id"] for n in snapshot["nodes"]}


# ---------------------------------------------------------------------------
# Targeting a publication by id
# ---------------------------------------------------------------------------


class TestPublicationTargeting:
    def test_get_mapping_summary_reads_the_publication(
        self,
        db_session: Session,
        session_factory,
        project: Project,
        admin_user: User,
    ) -> None:
        node_dt, edge_dt = _seed_tables(db_session, project)
        mapping = _seed_mapping(db_session, project, node_dt, edge_dt)
        pub = _publish_as(
            admin_user,
            project,
            db_session,
            source_type="network",
            source_id=mapping.id,
            visibility="org",
            label="Round 1",
        )
        db_session.commit()

        tool = QueryNetworkMappingTool(session_factory, project.id, admin_user.id)
        result = _run(
            tool,
            {
                "action": "get_mapping_summary",
                "mapping_id": str(pub.id),
                "kind": "publication",
            },
        )
        assert result["kind"] == "publication"
        assert result["display_name"] == "Team network"
