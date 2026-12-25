"""Snapshot embeds are public, so their graph carries no record ids."""

import uuid

from backend.api.embeds.public_payloads import opaque_graph_ids


def test_snapshot_graph_ids_are_replaced_and_edges_stay_connected() -> None:
    alpha, beta = str(uuid.uuid4()), str(uuid.uuid4())
    edge_id = str(uuid.uuid4())
    graph = {
        "source_kind": "entities",
        "nodes": [{"id": alpha, "label": "Alpha"}, {"id": beta, "label": "Beta"}],
        "edges": [{"id": edge_id, "source": alpha, "target": beta, "relationship_type": "knows"}],
        "stats": {"total_entities": 2},
    }

    opaque = opaque_graph_ids(graph)

    text = repr(opaque)
    for record_id in (alpha, beta, edge_id):
        assert record_id not in text
    [first, second] = opaque["nodes"]
    [edge] = opaque["edges"]
    assert (edge["source"], edge["target"]) == (first["id"], second["id"])
    assert [node["label"] for node in opaque["nodes"]] == ["Alpha", "Beta"]
    assert opaque["stats"] == {"total_entities": 2}


def test_edges_to_nodes_outside_the_snapshot_are_dropped() -> None:
    kept = str(uuid.uuid4())
    graph = {
        "nodes": [{"id": kept, "label": "Kept"}],
        "edges": [{"id": "x", "source": kept, "target": str(uuid.uuid4())}],
    }

    assert opaque_graph_ids(graph)["edges"] == []


def test_payloads_without_a_graph_are_unchanged() -> None:
    table = {"columns": ["a"], "rows": [[1]]}

    assert opaque_graph_ids(table) is table
