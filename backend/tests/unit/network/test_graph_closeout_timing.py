"""Maintenance timing excludes committed artifact generation and progress writes."""

import uuid
from types import SimpleNamespace
from unittest.mock import Mock

from backend.core.network.projections import geo_prewarm, materialization, materialization_closeout


def test_closeout_records_only_table_maintenance(monkeypatch):
    clock = [0.0]
    projection = SimpleNamespace(id=uuid.uuid4(), node_count=2, edge_count=1, metadata_json={})
    session = Mock()
    session.get.return_value = projection
    session.commit.side_effect = lambda: clock.__setitem__(0, clock[0] + 10)
    monkeypatch.setattr(
        materialization_closeout, "time", SimpleNamespace(perf_counter=lambda: clock[0])
    )
    monkeypatch.setattr(
        materialization, "materialize_network_graph_projection", lambda *a, **k: projection
    )
    monkeypatch.setattr(materialization, "_apply_graph_timeouts", lambda *a: None)
    monkeypatch.setattr(
        materialization, "_assert_committed_projection_present", lambda *a, **k: None
    )
    monkeypatch.setattr(
        materialization,
        "ensure_network_graph_binary_artifact",
        lambda *a, **k: clock.__setitem__(0, clock[0] + 100),
    )
    monkeypatch.setattr(
        geo_prewarm,
        "prewarm_network_graph_geo_world_artifact",
        lambda *a, **k: clock.__setitem__(0, clock[0] + 50),
    )

    def maintain(*a, **k):
        clock[0] += 3
        return True

    monkeypatch.setattr(
        materialization, "maintain_committed_network_graph_projection_tables", maintain
    )
    result = materialization_closeout._materialize_committed_network_graph_projection(
        session,
        project_id=uuid.uuid4(),
        tenant_id=None,
        progress_callback=lambda *a, **k: clock.__setitem__(0, clock[0] + 20),
    )
    assert result.metadata_json["post_commit_projection_table_maintenance_sec"] == 3
    assert result.metadata_json["post_commit_projection_table_maintenance_completed"] is True
    assert clock[0] > 200
