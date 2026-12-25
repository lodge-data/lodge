"""Unit checks for projection-backed network stats payloads."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from types import SimpleNamespace

from backend.api.network.projection_stats import _stats_graph_projection_meta


def test_stats_graph_projection_meta_preserves_route_projection_contract() -> None:
    projection = SimpleNamespace(
        id=uuid.uuid4(),
        graph_signature="stored",
        layout_algorithm="layout",
        node_count=10,
        edge_count=20,
        community_count=2,
        updated_at=datetime.now(timezone.utc),
    )
    graph_projection_meta = {
        "status": "fresh",
        "current_signature": "current",
        "signature": "current",
        "active_entity_graph_revision_id": str(uuid.uuid4()),
        "source_revision_manifest_id": str(uuid.uuid4()),
        "can_recompute": True,
        "queued_recompute": False,
    }

    assert (
        _stats_graph_projection_meta(
            projection,
            graph_projection_meta=graph_projection_meta,
        )
        == graph_projection_meta
    )
