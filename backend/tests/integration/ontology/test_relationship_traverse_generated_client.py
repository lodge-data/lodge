"""The generated Python client walks relationships through the real route."""

import sys
from pathlib import Path

import pytest

from backend.tests.integration.ontology.relationship_traverse_support import build_chain

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]

GENERATED = Path(__file__).resolve().parents[4] / "sdks" / "generated" / "python"


@pytest.fixture
def generated():
    sys.path.insert(0, str(GENERATED))
    try:
        yield
    finally:
        sys.path.remove(GENERATED.as_posix())
        for name in [m for m in sys.modules if m.startswith("lodge_api_client")]:
            del sys.modules[name]


def test_generated_python_client_walks_a_lineage_in_one_call(
    generated, admin_client, db_session, project
):
    (a, b, c), edges = build_chain(db_session, project, ["A", "B", "C"])

    from lodge_api_client import Client
    from lodge_api_client.api.ontology.traverse_relationships import sync_detailed
    from lodge_api_client.models.relationship_traverse_request import RelationshipTraverseRequest
    from lodge_api_client.models.relationship_traverse_request_direction import (
        RelationshipTraverseRequestDirection,
    )

    body = RelationshipTraverseRequest(
        start_entity_ids=[a.id],
        relationship_types=["mentored"],
        direction=RelationshipTraverseRequestDirection.OUT,
        max_depth=2,
    )
    client = Client(base_url="http://testserver").set_httpx_client(admin_client)

    response = sync_detailed(client=client, body=body, project_id=project.id)

    assert response.status_code == 200, response.content
    walk = response.parsed
    assert walk.depth_reached == 2
    assert walk.truncated is False
    assert [entity.canonical_name for entity in walk.entities] == ["A", "B", "C"]
    assert sorted(str(edge.id) for edge in walk.edges) == sorted(str(edge.id) for edge in edges)
