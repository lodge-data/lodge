"""Interactive token controls bind the same private viewer that queued analysis."""

import uuid

import pytest

from backend.core.network.projections import viewer_requests
from backend.core.network.projections.binary import requests
from backend.models.assets.embed_tokens import AssetEmbedToken
from backend.tests.integration.network.test_public_graph_embeds import (
    _public_client,
    _seed_interactive_graph,
)
from backend.tests.support.guest_access import define_dimension, restrict_operation

pytestmark = [pytest.mark.integration, pytest.mark.usefixtures("async_redis")]


def test_interactive_token_can_poll_cancel_and_page_only_its_own_analysis(
    db_session, project, monkeypatch
):
    token, source, _, token_id = _seed_interactive_graph(db_session, project)
    keys = define_dimension(db_session, project, "private-analysis", ["staff"])
    restrict_operation(db_session, keys, "entity", source.id, "export", "staff")
    db_session.commit()
    monkeypatch.setattr(viewer_requests, "INLINE_NODES", 0)
    monkeypatch.setattr(requests, "enqueue_asset_execution", lambda *args, **kwargs: None)
    client = _public_client(db_session)
    pending = client.get(f"/api/embeds/{token}/graph")
    assert pending.status_code == 202, pending.text
    detail = pending.json()["detail"]
    assert "project_id" not in detail and str(project.id) not in pending.text
    path = "/api" + detail["status_path"]
    assert client.get(path).json()["artifact_request"]["status"] == "queued"
    missing = path.rsplit("/", 1)[0] + "/" + str(uuid.uuid4())
    assert client.get(missing).status_code == 404
    assert client.post(path + "/cancel").status_code == 202
    assert client.get(path).json()["artifact_request"]["status"] == "cancelled"
    # A new explicit read retries the same viewer job; the type page keeps the
    # token-only preparation contract and does not leak project identity.
    page = client.get(f"/api/embeds/{token}/graph/type-counts?kind=entity&offset=100")
    assert page.status_code == 202, page.text
    assert "project_id" not in page.json()["detail"]
    saved = db_session.get(AssetEmbedToken, token_id)
    from datetime import datetime, timezone

    saved.revoked_at = datetime.now(timezone.utc)
    db_session.add(saved)
    db_session.commit()
    assert client.get(path).status_code == 404
    assert client.post(path + "/cancel").status_code == 404
