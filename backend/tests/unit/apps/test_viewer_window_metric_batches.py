"""Large display payloads read private metrics in bounded selections."""

import uuid

from backend.core.network.projections.contracts import ProjectedGraphWindow
from backend.core.network.projections.viewer_analysis import (
    ViewerAnalysis,
    with_viewer_window_metrics,
)


def test_5001_display_nodes_preserve_metrics_without_an_unbounded_private_get(monkeypatch):
    identifiers = [str(uuid.uuid4()) for _ in range(5001)]
    rows = [{"id": identity, "metrics": {"degree": 999}} for identity in identifiers]
    metrics = {"degree": 3, "pagerank": 0.2, "betweenness": 0.1, "community": 7}
    first = ViewerAnalysis(
        {identity: metrics for identity in identifiers[:5000]},
        {},
        {},
        summary={},
        request_id=uuid.uuid4(),
    )
    monkeypatch.setattr(
        "backend.core.network.projections.gated_counts.project_has_record_access",
        lambda *args: True,
    )
    requests = []

    def prepare(session, projection, *, entity_ids):
        requests.append(len(entity_ids))
        return first

    monkeypatch.setattr(
        "backend.core.network.projections.viewer_requests.request_viewer_analysis", prepare
    )
    selections = []

    def read(session, request_id, entity_ids):
        selections.append(len(entity_ids))
        return {"metrics": [{"entity_id": str(identity), **metrics} for identity in entity_ids]}

    monkeypatch.setattr(
        "backend.core.network.projections.viewer_analysis_authority.read_analysis", read
    )
    window = ProjectedGraphWindow(rows, [], {}, {}, "window", 5001, 0, False, False)
    from types import SimpleNamespace

    loaded = with_viewer_window_metrics(lambda *args, **kwargs: window)(
        None, projection=SimpleNamespace(project_id=uuid.uuid4())
    )
    assert loaded is window
    assert requests == [5000] and selections == [1]
    assert all(node["metrics"] == metrics for node in loaded.nodes)
