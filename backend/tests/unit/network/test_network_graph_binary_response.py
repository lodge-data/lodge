import gzip
import uuid
from types import SimpleNamespace

from fastapi import status

import backend.api.network.graph as graph_api
import backend.api.network.graph_binary_helpers as graph_binary_helpers
import backend.api.network.graph_binary_service as graph_binary_service
from backend.api.network.graph import (
    _binary_response_payload,
    _binary_window_preparing_response_if_worker_active,
    _stale_binary_headers,
)
from backend.core.authz.builtin_roles import BUILTIN_ROLE_CAPABILITIES
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.core.network.projections.binary import (
    _projection_bounds,
    _signed_array_type,
    _unsigned_array_type,
)


def test_binary_response_gzips_large_payload_when_accepted() -> None:
    payload = b"network-binary-payload" * 400_000
    artifact = {"sha256": "abc123"}
    projection = SimpleNamespace(id="projection-1")

    body, headers, response_status = _binary_response_payload(
        payload,
        artifact,
        projection,
        if_none_match=None,
        accept_encoding="br, gzip",
    )

    assert response_status == status.HTTP_200_OK
    assert headers["Content-Encoding"] == "gzip"
    assert headers["Vary"] == "Accept-Encoding"
    assert len(body) < len(payload)
    assert gzip.decompress(body) == payload


def test_binary_response_gzips_labeled_id_map_when_accepted() -> None:
    payload = b"network-binary-id-map" * 500_000
    artifact = {
        "sha256": "abc123",
        "render_mode": "id_map",
        "include_labels": True,
    }
    projection = SimpleNamespace(id="projection-1")

    body, headers, response_status = _binary_response_payload(
        payload,
        artifact,
        projection,
        if_none_match=None,
        accept_encoding="gzip",
    )

    assert response_status == status.HTTP_200_OK
    assert headers["Content-Encoding"] == "gzip"
    assert gzip.decompress(body) == payload


def test_binary_response_keeps_unlabeled_id_map_plain() -> None:
    payload = b"network-binary-id-map" * 500_000
    artifact = {
        "sha256": "abc123",
        "render_mode": "id_map",
        "include_labels": False,
    }
    projection = SimpleNamespace(id="projection-1")

    body, headers, response_status = _binary_response_payload(
        payload,
        artifact,
        projection,
        if_none_match=None,
        accept_encoding="gzip",
    )

    assert response_status == status.HTTP_200_OK
    assert body == payload
    assert "Content-Encoding" not in headers


def test_binary_response_keeps_small_payload_plain() -> None:
    payload = b"network-binary-payload"
    artifact = {"sha256": "abc123", "projection_id": "projection-from-artifact"}
    projection = SimpleNamespace(id="projection-1")

    body, headers, response_status = _binary_response_payload(
        payload,
        artifact,
        projection,
        if_none_match=None,
        accept_encoding="gzip",
    )

    assert response_status == status.HTTP_200_OK
    assert body == payload
    assert "Content-Encoding" not in headers
    assert headers["X-Lodge-Network-Graph-Projection"] == "projection-from-artifact"


def test_binary_response_returns_304_before_compression() -> None:
    payload = b"network-binary-payload" * 60_000
    artifact = {"sha256": "abc123"}
    projection = SimpleNamespace(id="projection-1")

    body, headers, response_status = _binary_response_payload(
        payload,
        artifact,
        projection,
        if_none_match='"abc123"',
        accept_encoding="gzip",
    )

    assert response_status == status.HTTP_304_NOT_MODIFIED
    assert body == b""
    assert headers["ETag"] == '"abc123"'
    assert "Content-Encoding" not in headers


def test_stale_binary_headers_mark_readable_background_refresh() -> None:
    execution = SimpleNamespace(status="queued")

    headers = _stale_binary_headers(
        projection_status="stale",
        current_signature="current-signature",
        execution=execution,
    )

    assert headers == {
        "X-Lodge-Network-Graph-Projection-Status": "stale",
        "X-Lodge-Network-Graph-Pending": "1",
        "X-Lodge-Network-Graph-Current-Signature": "current-signature",
        "X-Lodge-Network-Graph-Execution-Status": "queued",
    }


def test_binary_window_returns_preparing_while_worker_builds_artifact(
    monkeypatch,
) -> None:
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project = SimpleNamespace(id=project_id, tenant_id=tenant_id)
    # ``_window_miss_builds_inline`` sizes the inline/worker decision off the
    # projection, so the stub carries a node count. Large enough that the miss
    # takes the worker path, which is what this test is about.
    projection = SimpleNamespace(
        id=uuid.uuid4(), tenant_id=tenant_id, node_count=1_000_000
    )
    meta_calls: list[dict] = []

    def projection_meta(*_args, **kwargs):
        meta_calls.append(kwargs)
        return {"status": "fresh"}

    monkeypatch.setattr(
        graph_binary_helpers,
        "get_network_graph_binary_window_artifact_metadata",
        lambda *_args, **_kwargs: None,
    )
    # The helper resolves the gate-exclusion identity from the session before
    # asking for metadata; this unit passes a bare object() as the session.
    from backend.core.network.projections.binary.exclusion import NO_EXCLUSION

    monkeypatch.setattr(
        graph_binary_helpers,
        "projection_artifact_exclusion",
        lambda *_args, **_kwargs: NO_EXCLUSION,
    )
    monkeypatch.setattr(graph_binary_helpers, "_network_projection_meta", projection_meta)
    monkeypatch.setattr(
        graph_binary_helpers,
        "enqueue_network_graph_artifact_request",
        lambda *_args, **_kwargs: object(),
    )
    monkeypatch.setattr(
        graph_binary_helpers,
        "artifact_request_metadata",
        lambda _request: {"status": "queued"},
    )

    body, headers, response_status = _binary_window_preparing_response_if_worker_active(
        object(),
        project=project,
        projection=projection,
        projection_status="fresh",
        current_signature="signature",
        caller_capabilities=BUILTIN_ROLE_CAPABILITIES["editor"],
        max_nodes=50_000,
        max_edges=200_000,
        include_labels=False,
    )

    assert response_status == status.HTTP_202_ACCEPTED
    assert headers["X-Lodge-Network-Graph-Pending"] == "1"
    assert b"being prepared" in body
    # An artifact miss on a fresh projection is an artifact build, not a
    # projection build: no projection execution rides along to spin a badge.
    assert len(meta_calls) == 1 and "execution" not in meta_calls[0]
    assert meta_calls[0]["status"] == "fresh"


def test_binary_edge_cap_selects_window_even_when_node_cap_matches_projection(
    monkeypatch,
) -> None:
    project_id = uuid.uuid4()
    tenant_id = uuid.uuid4()
    project = SimpleNamespace(id=project_id, tenant_id=tenant_id)
    projection = SimpleNamespace(
        id=uuid.uuid4(), node_count=100, edge_count=10_000, tenant_id=tenant_id
    )
    observed: dict[str, int] = {}

    class Session:
        def get(self, _model, requested_id):
            assert requested_id == project_id
            return project

        def commit(self):
            # The 202 path commits the queued build before answering.
            pass

    monkeypatch.setattr(graph_binary_service, "get_session", lambda: SessionContext(Session()))
    monkeypatch.setattr(
        graph_binary_service,
        "_projection_status",
        lambda *_args, **_kwargs: (projection, "fresh", "signature"),
    )

    def prepare(_session, **kwargs):
        observed.update(
            max_nodes=kwargs["max_nodes"],
            max_edges=kwargs["max_edges"],
        )
        return (b"queued", {}, status.HTTP_202_ACCEPTED)

    monkeypatch.setattr(
        graph_binary_service,
        "_binary_window_preparing_response_if_worker_active",
        prepare,
    )

    response = graph_binary_service._build_binary_graph_response(
        project_id,
        caller_capabilities=frozenset(),
        include_labels=False,
        overview=False,
        ids_only=False,
        max_nodes=100,
        max_edges=10,
        if_none_match=None,
        accept_encoding=None,
    )

    assert response == (b"queued", {}, status.HTTP_202_ACCEPTED)
    assert observed == {"max_nodes": 100, "max_edges": 10}


class SessionContext:
    def __init__(self, session) -> None:
        self.session = session

    def __enter__(self):
        return self.session

    def __exit__(self, *_args):
        return False


def test_binary_builder_runs_under_authorized_project_tenant(monkeypatch) -> None:
    tenant_id = uuid.uuid4()
    original_tenant_id = uuid.uuid4()
    observed: list[uuid.UUID | None] = []

    def build(*_args):
        observed.append(get_tenant_id())
        return b"payload", {}, status.HTTP_200_OK

    monkeypatch.setattr(graph_api, "_build_binary_graph_response", build)

    with tenant_scope(original_tenant_id):
        result = graph_api._build_tenant_scoped_binary_graph_response(tenant_id)
        restored_tenant = get_tenant_id()

    assert result == (b"payload", {}, status.HTTP_200_OK)
    assert observed == [tenant_id]
    assert restored_tenant == original_tenant_id


def test_binary_format_uses_smallest_safe_integer_widths() -> None:
    assert _unsigned_array_type([0, 12, 255]) == "uint8"
    assert _unsigned_array_type([0, 256, 65_535]) == "uint16"
    assert _unsigned_array_type([65_536]) == "uint32"
    assert _signed_array_type([-32_768, 0, 32_767]) == "int16"
    assert _signed_array_type([-32_769, 0]) == "int32"
    assert _signed_array_type([32_768]) == "int32"


def test_binary_format_precomputes_projection_bounds() -> None:
    assert _projection_bounds([5.0, -2.0, 1.0], [3.0, 8.0, -4.0]) == {
        "min_x": -2.0,
        "min_y": -4.0,
        "max_x": 5.0,
        "max_y": 8.0,
    }
    assert _projection_bounds([], []) == {
        "min_x": -1,
        "min_y": -1,
        "max_x": 1,
        "max_y": 1,
    }


def test_fresh_projection_meta_carries_no_projection_execution(monkeypatch) -> None:
    import backend.api.network.projection_state as projection_state

    running = SimpleNamespace(status="running")
    lookups: list[str] = []

    def latest(*_args, **_kwargs):
        lookups.append("latest")
        return running

    monkeypatch.setattr(projection_state, "_latest_projection_execution", latest)
    monkeypatch.setattr(
        projection_state, "_execution_meta", lambda row, **_k: {"status": row.status}
    )
    monkeypatch.setattr(projection_state, "active_entity_graph_revision_id", lambda *_a, **_k: None)

    def meta(status_value: str) -> dict:
        return projection_state._network_projection_meta(
            object(),
            project_id=uuid.uuid4(),
            tenant_id=None,
            projection=None,
            status=status_value,
            current_signature="signature",
            can_recompute=False,
        )

    fresh = meta("fresh")
    # A no-op rebuild of a fresh projection must not read as "recomputing".
    assert "execution" not in fresh and "queued_recompute" not in fresh
    assert lookups == []
    stale = meta("stale")
    assert stale["queued_recompute"] is True
    assert stale["execution"] == {"status": "running"}
    assert lookups == ["latest"]
