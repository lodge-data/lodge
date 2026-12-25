from __future__ import annotations

from backend.api.network.graph_binary_params import (
    DEFAULT_BINARY_MAX_EDGES,
    DEFAULT_BINARY_MAX_NODES,
)


def test_default_binary_graph_route_enforces_a_bounded_window(
    admin_client, project, monkeypatch
) -> None:
    observed: dict[str, int | None] = {}

    def capture_limits(*args):
        observed["max_nodes"] = args[6]
        observed["max_edges"] = args[7]
        return b"graph", {}, 200

    monkeypatch.setattr(
        "backend.api.network.graph_binary_route._build_tenant_scoped_binary_graph_response",
        capture_limits,
    )

    response = admin_client.get("/api/network/graph/binary", params={"project_id": str(project.id)})

    assert response.status_code == 200, response.text
    assert observed == {
        "max_nodes": DEFAULT_BINARY_MAX_NODES,
        "max_edges": DEFAULT_BINARY_MAX_EDGES,
    }
