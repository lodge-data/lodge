from __future__ import annotations

import pytest
from sqlmodel import Session

from backend.core.publishing.network import NetworkPublishAdapter
from backend.models.projects.projects import Project
from backend.tests.unit.publishing.network_adapter_helpers import (
    record_network_workspace_edit,
    seed_edge_table,
    seed_entity_workspace,
    seed_mapping,
    seed_mapping_workspace,
    seed_node_table,
    snapshot_as_owner,
)

pytestmark = pytest.mark.integration


class TestLayoutAndFilterCapture:
    """Workspace metadata + settings flow into publication payloads."""

    def test_entity_workspace_publication_includes_workspace_metadata(
        self, db_session: Session, project: Project
    ) -> None:
        ws = seed_entity_workspace(db_session, project)
        record_network_workspace_edit(db_session, project, ws)
        ws.description = "Research network for ABC study"
        ws.settings_json = {
            "color_mode": "entity_type",
            "size_mode": "mention_count",
            "layout": {
                "engine": "force",
                "node_positions": {
                    "alice-id": {"x": 12.5, "y": -3.2},
                    "bob-id": {"x": -4.1, "y": 7.8},
                },
            },
            "filters": [
                {"field": "entity_type", "op": "in", "values": ["person"]},
            ],
        }
        db_session.commit()
        db_session.refresh(ws)

        payload, _ = NetworkPublishAdapter().build_snapshot(
            db_session, ws.id, project_id=project.id
        )

        assert payload["workspace"] is not None
        assert payload["workspace"]["id"] == str(ws.id)
        assert payload["workspace"]["name"] == "Research network"
        assert payload["workspace"]["description"] == "Research network for ABC study"
        assert payload["workspace"]["source_type"] == "entities"

        ws_settings = payload["workspace"]["settings_json"]
        assert ws_settings["color_mode"] == "entity_type"
        assert ws_settings["layout"]["engine"] == "force"
        assert ws_settings["layout"]["node_positions"]["alice-id"] == {"x": 12.5, "y": -3.2}
        assert ws_settings["filters"][0]["field"] == "entity_type"

        assert payload["settings"] == ws_settings
        assert "published_at" in payload

    def test_mapping_workspace_publication_includes_workspace_settings(
        self, db_session: Session, project: Project
    ) -> None:
        node_dt = seed_node_table(db_session, project)
        edge_dt = seed_edge_table(db_session, project)
        mapping = seed_mapping(db_session, project, node_dt, edge_dt)
        ws = seed_mapping_workspace(db_session, project, mapping)
        record_network_workspace_edit(db_session, project, ws)
        ws.description = "Team org chart"
        ws.settings_json = {
            "layout": {"engine": "circular"},
            "filters": [{"field": "dept", "op": "eq", "value": "eng"}],
            "color_by": "dept",
        }
        db_session.commit()
        db_session.refresh(ws)

        payload, source_name = snapshot_as_owner(db_session, project, ws.id)

        assert payload["workspace"] is not None
        assert payload["workspace"]["id"] == str(ws.id)
        assert payload["workspace"]["name"] == "Team workspace"
        assert payload["workspace"]["description"] == "Team org chart"
        assert payload["workspace"]["source_type"] == "mapping"
        assert payload["workspace"]["settings_json"]["layout"] == {"engine": "circular"}
        assert payload["workspace"]["settings_json"]["color_by"] == "dept"

        assert payload["settings"]["layout"] == {"engine": "circular"}
        assert payload["settings"]["filters"][0]["field"] == "dept"

        assert payload["mapping"]["display_name"] == "Team network"
        assert source_name == "Team workspace"

    def test_legacy_mapping_id_publication_has_no_workspace_block(
        self, db_session: Session, project: Project
    ) -> None:
        node_dt = seed_node_table(db_session, project)
        edge_dt = seed_edge_table(db_session, project)
        mapping = seed_mapping(db_session, project, node_dt, edge_dt)

        payload, source_name = snapshot_as_owner(db_session, project, mapping.id)

        assert payload["workspace"] is None
        assert payload["settings"] == {}
        assert source_name == "Team network"
        assert payload["mapping"]["display_name"] == "Team network"

    def test_settings_json_is_deep_copied(self, db_session: Session, project: Project) -> None:
        ws = seed_entity_workspace(db_session, project)
        record_network_workspace_edit(db_session, project, ws)
        ws.settings_json = {
            "color_mode": "entity_type",
            "layout": {
                "engine": "force",
                "node_positions": {"alice-id": {"x": 12.5, "y": -3.2}},
            },
        }
        db_session.commit()
        db_session.refresh(ws)

        payload, _ = NetworkPublishAdapter().build_snapshot(
            db_session, ws.id, project_id=project.id
        )
        payload["workspace"]["settings_json"]["layout"]["node_positions"]["alice-id"]["x"] = 999
        payload["settings"]["layout"]["engine"] = "circular"

        db_session.refresh(ws)
        assert ws.settings_json["layout"]["node_positions"]["alice-id"]["x"] == 12.5
        assert ws.settings_json["layout"]["engine"] == "force"
