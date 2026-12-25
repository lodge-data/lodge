from __future__ import annotations

import uuid

import pytest
from sqlmodel import Session

from backend.core.publishing.network import NetworkPublishAdapter
from backend.models.access.users import User
from backend.models.projects.projects import Project
from backend.models.workspaces.network import NetworkWorkspace
from backend.tests.unit.publishing.network_adapter_helpers import (
    seed_edge_table,
    seed_entity_workspace,
    seed_mapping,
    seed_mapping_workspace,
    seed_node_table,
    snapshot_as_owner,
)

pytestmark = pytest.mark.integration


class TestNetworkPublishAdapterWorkspaceId:
    """The adapter accepts a NetworkWorkspace id as source_id and
    dispatches to the right snapshot strategy based on source_type."""

    def test_entity_workspace_snapshots_project_entity_graph(
        self, db_session: Session, project: Project
    ) -> None:
        ws = seed_entity_workspace(db_session, project)

        payload, source_name = NetworkPublishAdapter().build_snapshot(
            db_session, ws.id, project_id=project.id
        )

        assert source_name == "Research network"
        assert payload["source_kind"] == "entities"
        assert payload["settings"] == {"color_mode": "entity_type"}
        labels = {n["label"] for n in payload["nodes"]}
        assert labels == {"Alice", "Bob"}
        assert len(payload["edges"]) == 1
        assert payload["stats"]["total_entities"] == 2

    def test_mapping_workspace_reuses_mapping_snapshot(
        self, db_session: Session, project: Project
    ) -> None:
        node_dt = seed_node_table(db_session, project)
        edge_dt = seed_edge_table(db_session, project)
        mapping = seed_mapping(db_session, project, node_dt, edge_dt)
        ws = seed_mapping_workspace(db_session, project, mapping)

        payload, source_name = snapshot_as_owner(db_session, project, ws.id)

        assert source_name == "Team workspace"
        assert payload["source_kind"] == "mapping"
        assert payload["mapping"]["display_name"] == "Team network"
        assert len(payload["nodes"]) == 4

    def test_mapping_source_without_mapping_id_raises(
        self, db_session: Session, project: Project
    ) -> None:
        ws = NetworkWorkspace(
            project_id=project.id,
            name="Orphan",
            source_type="mapping",
            mapping_id=None,
        )
        db_session.add(ws)
        db_session.commit()
        db_session.refresh(ws)

        with pytest.raises(LookupError):
            NetworkPublishAdapter().build_snapshot(db_session, ws.id, project_id=project.id)

    def test_cross_project_workspace_is_rejected(
        self,
        db_session: Session,
        project: Project,
        admin_user: User,
    ) -> None:
        ws = seed_entity_workspace(db_session, project)
        other = Project(id=uuid.uuid4(), name="Other", owner_id=admin_user.id)
        db_session.add(other)
        db_session.commit()

        with pytest.raises(LookupError):
            NetworkPublishAdapter().build_snapshot(db_session, ws.id, project_id=other.id)

    def test_entity_graph_missing_projection_rejects_without_live_graph(
        self,
        db_session: Session,
        project: Project,
    ) -> None:
        """Entity publication must not build a live graph when projection is missing."""
        import backend.core.publishing.network as network_mod

        ws = NetworkWorkspace(
            project_id=project.id,
            name="No projection",
            source_type="entities",
        )
        db_session.add(ws)
        db_session.commit()
        db_session.refresh(ws)

        assert not hasattr(network_mod, "build_project_graph")

        with pytest.raises(ValueError, match="fresh graph projection"):
            NetworkPublishAdapter().build_snapshot(db_session, ws.id, project_id=project.id)
