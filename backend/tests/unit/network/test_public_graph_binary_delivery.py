"""Public binary routes queue cold artifacts and stream warm ones."""

from __future__ import annotations

import uuid
from types import SimpleNamespace

from fastapi.responses import JSONResponse, StreamingResponse

from backend.api.embeds.public_graph_delivery import public_graph_binary_response


def _request(*, status: str, blob_key: str | None = None):
    return SimpleNamespace(
        id=uuid.uuid4(),
        request_kind="public",
        status=status,
        stage="queued",
        rows_processed=0,
        rows_total=None,
        heartbeat_at=None,
        cancel_requested_at=None,
        last_error=None,
        sha256="a" * 64 if blob_key else None,
        byte_size=4 if blob_key else None,
        node_count=2 if blob_key else None,
        edge_count=1 if blob_key else None,
        blob_key=blob_key,
    )


def _scope():
    tenant_id = uuid.uuid4()
    return SimpleNamespace(
        token=SimpleNamespace(id=uuid.uuid4()),
        publication=SimpleNamespace(
            project_id=uuid.uuid4(),
            project_branch_id=uuid.uuid4(),
            tenant_id=tenant_id,
        ),
        projection=SimpleNamespace(id=uuid.uuid4()),
    )


def test_cold_public_graph_queues_exact_branch_request(monkeypatch) -> None:
    scope = _scope()
    project = SimpleNamespace(
        id=scope.publication.project_id,
        tenant_id=scope.publication.tenant_id,
    )
    request = _request(status="queued")
    seen = {}

    class Session:
        def get(self, model, identifier):
            del model, identifier
            return project

    def enqueue(_session, **kwargs):
        seen.update(kwargs)
        return request

    monkeypatch.setattr(
        "backend.api.embeds.public_graph_delivery.enqueue_network_graph_artifact_request",
        enqueue,
    )
    response = public_graph_binary_response(Session(), scope=scope, mode="full", if_none_match=None)

    assert isinstance(response, JSONResponse)
    assert response.status_code == 202
    assert seen["request_kind"] == "public"
    assert seen["project_branch_id"] == scope.publication.project_branch_id
    assert seen["variant"] == "full"


def test_warm_public_graph_streams_plaintext_object(monkeypatch) -> None:
    scope = _scope()
    project = SimpleNamespace(
        id=scope.publication.project_id,
        tenant_id=scope.publication.tenant_id,
    )
    request = _request(status="succeeded", blob_key="public-graph/output.bin")

    class Session:
        def get(self, model, identifier):
            del model, identifier
            return project

    monkeypatch.setattr(
        "backend.api.embeds.public_graph_delivery.enqueue_network_graph_artifact_request",
        lambda *_args, **_kwargs: request,
    )
    monkeypatch.setattr(
        "backend.api.embeds.public_graph_delivery._stored_output_is_current",
        lambda _request: True,
    )
    monkeypatch.setattr(
        "backend.api.embeds.public_graph_delivery.get_object_storage",
        lambda: SimpleNamespace(),
    )
    response = public_graph_binary_response(Session(), scope=scope, mode="full", if_none_match=None)

    assert isinstance(response, StreamingResponse)
    assert response.headers["content-length"] == "4"
    assert response.headers["etag"] == f'"{"a" * 64}"'
    assert response.headers.get("content-encoding") is None


def test_cancelled_public_graph_does_not_poll_forever(monkeypatch) -> None:
    scope = _scope()
    project = SimpleNamespace(
        id=scope.publication.project_id,
        tenant_id=scope.publication.tenant_id,
    )

    class Session:
        def get(self, model, identifier):
            del model, identifier
            return project

    monkeypatch.setattr(
        "backend.api.embeds.public_graph_delivery.enqueue_network_graph_artifact_request",
        lambda *_args, **_kwargs: _request(status="cancelled"),
    )
    response = public_graph_binary_response(Session(), scope=scope, mode="full", if_none_match=None)

    assert isinstance(response, JSONResponse)
    assert response.status_code == 409
