"""Input and tool-contract coverage for ontology traversal."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from types import SimpleNamespace

from backend.core.agent.network_traversal import TraverseOntologyTool
from backend.core.agent.network_traversal.contracts import parse_request
from backend.core.agent.network_traversal.sources import collect_source_refs
from backend.models.access.users import User
from backend.models.projects.projects import Project


def test_schema_is_bounded_read_only_and_citation_required(
    session_factory,
    project: Project,
    admin_user: User,
) -> None:
    tool = TraverseOntologyTool(session_factory, project.id, user_id=admin_user.id)
    parameters = tool.schema()["parameters"]

    assert tool.is_read_only() is True
    assert tool.requires_source_refs() is True
    assert parameters["properties"]["max_hops"]["maximum"] == 6
    assert parameters["properties"]["max_nodes"]["maximum"] == 1_000
    assert parameters["properties"]["start_entity_ids"]["maxItems"] == 10


def test_validation_rejects_unsafe_shapes_and_bounds() -> None:
    assert "error" in parse_request({})
    assert "invalid entity UUID" in parse_request(
        {"start_entity_ids": ["not-a-uuid"]}
    )["error"]
    assert "direction" in parse_request(
        {"start_entity_ids": [str(uuid.uuid4())], "direction": "sideways"}
    )["error"]
    assert "max_nodes" in parse_request(
        {
            "start_entity_ids": [str(uuid.uuid4()), str(uuid.uuid4())],
            "max_nodes": 1,
        }
    )["error"]


def test_source_reference_limit_reports_complete_count() -> None:
    projection = SimpleNamespace(
        id=uuid.uuid4(),
        node_count=300,
        edge_count=0,
        updated_at=datetime.now(UTC),
    )
    nodes = {}
    for index in range(300):
        entity_id = uuid.uuid4()
        nodes[entity_id] = {
            "id": str(entity_id),
            "label": f"Node {index}",
            "source_asset_kind": None,
            "source_asset_id": None,
            "source_locator": None,
        }

    refs, truncated, total = collect_source_refs(
        projection=projection,
        nodes=nodes,
        edges={},
    )

    assert len(refs) == 256
    assert truncated is True
    assert total == 301
