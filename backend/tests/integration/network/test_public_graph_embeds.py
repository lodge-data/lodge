"""Security and behavior coverage for interactive public graph embeds."""

from __future__ import annotations

import uuid
from contextlib import nullcontext
from datetime import datetime, timezone

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlmodel import Session, select

from backend.api.embeds import public_router
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import _current_tenant_id, tenant_scope
from backend.core.network.projections import (
    load_network_graph_projection,
    load_projected_graph_window,
    materialize_network_graph_projection,
)
from backend.core.network.projections.binary import NETWORK_GRAPH_BINARY_FORMAT
from backend.core.network.projections.binary.public_format import _unpack_payload
from backend.models.access.users import User
from backend.models.assets.embed_telemetry import PublicEmbedTelemetry
from backend.models.knowledge.entities import Entity, EntityRelationship
from backend.models.projects.projects import Project
from backend.models.publishing import PublishedDataset
from backend.models.workspaces.network import NetworkWorkspace
from backend.models.workspaces.network_graph_artifact_requests import NetworkGraphArtifactRequest
from backend.modules.asset_graph.assets.network_graph_binary_artifact import (
    _ArtifactMonitor,
    materialize_network_graph_binary_artifact,
)
from backend.modules.asset_graph.runtime.runner import RunContext
from backend.modules.embeds import InvalidEmbedTokenError, issue_embed_token
from backend.modules.permissions import add_member
from backend.tests.integration.apps.asset_embeds_helpers import _bind_session, _make_app
from backend.tests.support.branch_worker import branch_worker_scope
from backend.tests.support.guest_access import (
    define_dimension,
    grant_principal,
    restrict_entity,
    restrict_operation,
)

pytestmark = pytest.mark.integration


def _public_client(db_session: Session) -> TestClient:
    _bind_session(db_session)
    app = FastAPI()
    app.include_router(public_router, prefix="/api")
    return TestClient(app)


def _seed_interactive_graph(
    db_session: Session,
    project: Project,
) -> tuple[str, Entity, Entity, uuid.UUID]:
    source = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="facility",
        canonical_name="Green Bay Plant",
        mention_count=8,
        source_documents=["facility-record"],
    )
    target = Entity(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type="organization",
        canonical_name="Example Foods",
        mention_count=5,
        source_documents=["ownership-record"],
    )
    relationship = EntityRelationship(
        tenant_id=project.tenant_id,
        project_id=project.id,
        from_entity_id=source.id,
        to_entity_id=target.id,
        relationship_type="owned_by",
        properties={},
    )
    workspace = NetworkWorkspace(
        tenant_id=project.tenant_id,
        project_id=project.id,
        name="Public supply network",
        source_type="entities",
    )
    db_session.add_all([source, target, relationship, workspace])
    db_session.flush()
    publication = PublishedDataset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_type="network",
        source_id=workspace.id,
        source_name_at_publish=workspace.name,
        published_by=project.owner_id,
        visibility="org",
        label="Public network",
        payload={"source_kind": "entities", "nodes": [], "edges": []},
    )
    db_session.add(publication)
    db_session.flush()
    materialize_network_graph_projection(
        db_session,
        project_id=project.id,
        tenant_id=project.tenant_id,
        prewarm_binary_artifacts=True,
    )
    issued = issue_embed_token(
        db_session,
        asset_kind="published_dataset",
        asset_id=publication.id,
        tenant_id=project.tenant_id,
        content_mode="interactive_network",
    )
    db_session.commit()
    return issued.plaintext, source, target, issued.id


def test_interactive_mode_rejects_non_network_and_view_cap(
    db_session: Session,
    project: Project,
) -> None:
    publication = PublishedDataset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_type="document_workspace",
        source_id=None,
        source_name_at_publish="Document",
        published_by=project.owner_id,
        visibility="org",
        label="Document",
    )
    db_session.add(publication)
    db_session.flush()

    with pytest.raises(InvalidEmbedTokenError, match="entity-network"):
        issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=publication.id,
            content_mode="interactive_network",
        )

    publication.source_type = "network"
    publication.source_id = uuid.uuid4()
    publication.payload = {"source_kind": "entities"}
    db_session.add(publication)
    db_session.flush()
    with pytest.raises(InvalidEmbedTokenError, match="cannot use max_views"):
        issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=publication.id,
            content_mode="interactive_network",
            max_views=10,
        )


def test_issue_rejects_cross_tenant_publication(
    db_session: Session,
    project: Project,
) -> None:
    publication = PublishedDataset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_type="document_workspace",
        source_id=None,
        source_name_at_publish="Private tenant publication",
        published_by=project.owner_id,
        visibility="org",
        label="Private tenant publication",
    )
    db_session.add(publication)
    db_session.flush()

    with pytest.raises(InvalidEmbedTokenError, match="not found"):
        issue_embed_token(
            db_session,
            asset_kind="published_dataset",
            asset_id=publication.id,
            tenant_id=uuid.uuid4(),
        )


def test_public_graph_returns_only_opaque_handles_and_supports_neighborhoods(
    db_session: Session,
    project: Project,
    redis_client,
) -> None:
    plaintext, source, target, _ = _seed_interactive_graph(db_session, project)
    client = _public_client(db_session)

    with principal_scope(None):
        response = client.get(f"/api/embeds/{plaintext}/graph?max_nodes=25")

    assert response.status_code == 200, response.text
    body = response.json()
    serialized = response.text
    assert str(project.id) not in serialized
    assert str(project.tenant_id) not in serialized
    assert str(source.id) not in serialized
    assert str(target.id) not in serialized
    assert body["meta"]["type_counts"] == {"facility": 1, "organization": 1}
    assert body["meta"]["relationship_type_counts"] == {"owned_by": 1}
    assert {node["label"] for node in body["nodes"]} == {
        "Example Foods",
        "Green Bay Plant",
    }
    assert all(
        set(node)
        <= {
            "id",
            "label",
            "entity_type",
            "mention_count",
            "source_document_count",
            "metrics",
            "x",
            "y",
            "lod_rank",
        }
        for node in body["nodes"]
    )

    center = body["nodes"][0]["id"]
    focused = client.get(
        f"/api/embeds/{plaintext}/graph",
        params={"center": center, "hops": 1, "max_nodes": 25},
    )
    assert focused.status_code == 200, focused.text
    focused_body = focused.json()
    assert focused_body["meta"]["graph_window"]["mode"] == "focus"
    assert focused_body["meta"]["graph_window"]["center_node_id"]
    assert str(source.id) not in focused.text
    assert str(target.id) not in focused.text

    tampered = client.get(
        f"/api/embeds/{plaintext}/graph",
        params={"center": center[:-1] + ("0" if center[-1] != "0" else "1")},
    )
    assert tampered.status_code == 404


def test_public_binary_graph_contains_full_graph_without_internal_ids(
    db_session: Session,
    project: Project,
    redis_client,
    monkeypatch,
) -> None:
    plaintext, source, target, _ = _seed_interactive_graph(db_session, project)
    client = _public_client(db_session)

    overview = client.get(f"/api/embeds/{plaintext}/graph/binary?mode=overview")
    full = client.get(f"/api/embeds/{plaintext}/graph/binary?mode=full")

    assert overview.status_code == 202, overview.text
    assert full.status_code == 202, full.text
    db_session.commit()
    monkeypatch.setattr("backend.workers.runtime.get_session", lambda: nullcontext(db_session))
    monkeypatch.setattr(_ArtifactMonitor, "_persist", lambda *_args: None)
    monkeypatch.setattr(_ArtifactMonitor, "cancel_requested", lambda *_args: False)
    monkeypatch.setattr(_ArtifactMonitor, "cancel_requested_fresh", lambda *_args: False)
    for response in (overview, full):
        request = db_session.get(
            NetworkGraphArtifactRequest,
            uuid.UUID(response.json()["artifact_request"]["id"]),
        )
        assert request is not None
        materialize_network_graph_binary_artifact(
            context=RunContext(
                session=db_session,
                upstream={},
                now=datetime.now(timezone.utc),
                partition_key=str(request.id),
            )
        )

    overview = client.get(f"/api/embeds/{plaintext}/graph/binary?mode=overview")
    full = client.get(f"/api/embeds/{plaintext}/graph/binary?mode=full")

    assert overview.status_code == 200
    assert full.status_code == 200
    overview_header, _ = _unpack_payload(overview.content)
    full_header, full_arrays = _unpack_payload(full.content)
    assert overview.headers["x-lodge-network-graph-format"] == NETWORK_GRAPH_BINARY_FORMAT
    assert overview_header["format"] == NETWORK_GRAPH_BINARY_FORMAT
    assert full_header["format"] == NETWORK_GRAPH_BINARY_FORMAT
    assert overview_header["node_count"] == 2
    assert full_header["node_count"] == 2
    assert full_header["edge_count"] == 1
    assert full_header["projection_id"] == "public"
    assert "project_id" not in full_header
    assert full_header["node_id_encoding"] == "opaque32"
    assert full_header["interaction_ready"] is True
    assert set(full_header["node_labels"]) == {"Green Bay Plant", "Example Foods"}
    assert full_header["arrays"][0] == ["node_opaque", "uint8", 64]
    assert len(full_arrays[0][1]) == 64
    for internal_id in (project.id, project.tenant_id, source.id, target.id):
        assert str(internal_id).encode() not in overview.content
        assert str(internal_id).encode() not in full.content
        assert internal_id.bytes not in overview.content
        assert internal_id.bytes not in full.content

    cached = client.get(
        f"/api/embeds/{plaintext}/graph/binary?mode=full",
        headers={"If-None-Match": full.headers["etag"]},
    )
    assert cached.status_code == 304
    assert cached.content == b""


def test_snapshot_token_cannot_access_live_graph(
    db_session: Session,
    project: Project,
    redis_client,
) -> None:
    publication = PublishedDataset(
        tenant_id=project.tenant_id,
        project_id=project.id,
        source_type="network",
        source_id=uuid.uuid4(),
        source_name_at_publish="Snapshot",
        published_by=project.owner_id,
        visibility="org",
        label="Snapshot",
        payload={"source_kind": "entities"},
    )
    db_session.add(publication)
    db_session.flush()
    issued = issue_embed_token(
        db_session,
        asset_kind="published_dataset",
        asset_id=publication.id,
        tenant_id=project.tenant_id,
    )
    db_session.commit()

    response = _public_client(db_session).get(f"/api/embeds/{issued.plaintext}/graph")

    assert response.status_code == 404
    assert response.json() == {"detail": "embed not found"}


def test_telemetry_is_allowlisted_privacy_safe_and_summarized(
    db_session: Session,
    project: Project,
    admin_user: User,
    redis_client,
) -> None:
    plaintext, _, _, token_id = _seed_interactive_graph(db_session, project)
    client = _public_client(db_session)
    session_id = uuid.uuid4()

    response = client.post(
        f"/api/embeds/{plaintext}/telemetry",
        json={
            "session_id": str(session_id),
            "events": [
                {
                    "event_type": "search",
                    "properties": {
                        "query": "secret supplier name",
                        "query_length": 20,
                        "result_count": 3,
                        "picked": True,
                        "url": "https://private.example/path",
                    },
                },
                {
                    "event_type": "node_selected",
                    "properties": {
                        "entity_type": "facility",
                        "degree": 12,
                        "node_id": str(uuid.uuid4()),
                    },
                },
                {
                    "event_type": "session_ended",
                    "properties": {"duration_seconds": 90},
                },
                {
                    "event_type": "error",
                    "properties": {
                        "stage": "secret supplier name",
                        "status": "customer@example.com",
                        "latency_ms": "not-a-number",
                    },
                },
                {
                    "event_type": "cta_clicked",
                    "properties": {
                        "target": "promotion",
                        "url": "https://github.com/private/repo",
                    },
                },
                {
                    "event_type": "cta_clicked",
                    "properties": {
                        "target": "community",
                        "url": "https://join.slack.com/private",
                    },
                },
            ],
        },
    )

    assert response.status_code == 202, response.text
    assert response.json() == {"accepted": 6}
    rows = db_session.exec(
        select(PublicEmbedTelemetry).where(PublicEmbedTelemetry.embed_token_id == token_id)
    ).all()
    assert len(rows) == 6
    serialized = str([row.properties for row in rows])
    assert "secret supplier" not in serialized
    assert "private.example" not in serialized
    assert "node_id" not in serialized
    assert rows[0].properties == {
        "query_length": 20,
        "result_count": 3,
        "picked": True,
    }
    assert rows[3].properties == {}
    assert rows[4].properties == {"target": "promotion"}
    assert rows[5].properties == {"target": "community"}

    tenant_context = _current_tenant_id.set(project.tenant_id)
    try:
        _bind_session(db_session)
        app = _make_app(admin_user)
        summary = TestClient(app).get(
            f"/api/embeds/{token_id}/telemetry/summary",
            params={"days": 30},
        )
    finally:
        _current_tenant_id.reset(tenant_context)
    assert summary.status_code == 200, summary.text
    assert summary.json() == {
        "days": 30,
        "events": 6,
        "sessions": 1,
        "views": 0,
        "graph_loads": 0,
        "searches": 1,
        "selections": 1,
        "neighborhood_expansions": 0,
        "filter_changes": 0,
        "cta_clicks": 2,
        "promotion_clicks": 1,
        "community_clicks": 1,
        "errors": 1,
        "average_session_seconds": 90.0,
        "top_selected_entity_types": [{"entity_type": "facility", "count": 1}],
    }


def test_public_search_is_projection_scoped_and_hides_internal_ids(
    db_session: Session,
    project: Project,
    redis_client,
) -> None:
    plaintext, source, target, _ = _seed_interactive_graph(db_session, project)
    db_session.execute(
        text(
            """
            CREATE TEMP TABLE entity_search_terms (
                entity_id uuid NOT NULL,
                project_id uuid NOT NULL,
                tenant_id uuid,
                search_text text NOT NULL,
                mention_count integer NOT NULL,
                archived_at timestamptz
            ) ON COMMIT PRESERVE ROWS
            """
        )
    )
    db_session.execute(
        text(
            """
            INSERT INTO entity_search_terms
                (entity_id, project_id, tenant_id, search_text, mention_count)
            VALUES
                (:source_id, :project_id, :tenant_id, 'Green Bay Plant', 8),
                (:target_id, :project_id, :tenant_id, 'Example Foods', 5)
            """
        ),
        {
            "source_id": source.id,
            "target_id": target.id,
            "project_id": project.id,
            "tenant_id": project.tenant_id,
        },
    )

    response = _public_client(db_session).post(
        f"/api/embeds/{plaintext}/graph/search",
        json={"q": "Green Bay"},
    )

    assert response.status_code == 200, response.text
    body = response.json()
    assert [item["canonical_name"] for item in body["results"]] == ["Green Bay Plant"]
    assert str(source.id) not in response.text
    assert str(target.id) not in response.text
    assert set(body["results"][0]) == {
        "id",
        "canonical_name",
        "entity_type",
        "mention_count",
    }

    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", target.id, "embed", "public")
    db_session.commit()

    blocked_response = _public_client(db_session).post(
        f"/api/embeds/{plaintext}/graph/search",
        json={"q": "Example Foods"},
    )

    assert blocked_response.status_code == 200, blocked_response.text
    assert blocked_response.json()["results"] == []


def test_public_graph_window_hides_an_embed_restricted_entity_the_signed_in_read_shows(
    db_session: Session,
    project: Project,
    normal_user: User,
    redis_client,
) -> None:
    plaintext, source, target, _ = _seed_interactive_graph(db_session, project)
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", target.id, "embed", "public")
    db_session.commit()

    response = _public_client(db_session).get(f"/api/embeds/{plaintext}/graph?max_nodes=25")

    assert response.status_code == 200, response.text
    body = response.json()
    assert {node["label"] for node in body["nodes"]} == {"Green Bay Plant"}
    assert body["edges"] == []
    assert "Example Foods" not in response.text
    # Counts are taken after the embed filter.
    assert body["meta"]["total_entities"] == 1
    assert body["meta"]["total_relationships"] == 0
    assert body["meta"]["type_counts"] == {"facility": 1}

    # The signed-in reader is a member: reading a project is a membership, not a tenant fact.
    add_member(
        db_session,
        project_id=project.id,
        user_id=normal_user.id,
        role="viewer",
        added_by=project.owner_id,
    )
    db_session.commit()
    reader = AccessPrincipal("user", str(normal_user.id))
    with tenant_scope(project.tenant_id), principal_scope(reader):
        projection = load_network_graph_projection(
            db_session, project_id=project.id, tenant_id=project.tenant_id
        )
        assert projection is not None
        window = load_projected_graph_window(
            db_session, projection=projection, max_nodes=25, max_edges=25
        )
    assert {node["label"] for node in window.nodes} == {"Green Bay Plant", "Example Foods"}


def test_public_graph_window_hides_a_read_restricted_entity(
    db_session: Session,
    project: Project,
    redis_client,
) -> None:
    plaintext, source, target, _ = _seed_interactive_graph(db_session, project)
    defined = define_dimension(db_session, project, "team", ["staff"])
    restrict_entity(db_session, defined, target.id, "staff")
    db_session.commit()

    response = _public_client(db_session).get(f"/api/embeds/{plaintext}/graph?max_nodes=25")

    assert response.status_code == 200, response.text
    assert {node["label"] for node in response.json()["nodes"]} == {"Green Bay Plant"}
    assert response.json()["meta"]["total_entities"] == 1


def test_public_binary_graph_is_refused_for_a_project_with_restrictions(
    db_session: Session,
    project: Project,
    normal_user: User,
    redis_client,
) -> None:
    plaintext, _, target, token_id = _seed_interactive_graph(db_session, project)
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", target.id, "embed", "public")
    grant_principal(db_session, defined, AccessPrincipal("user", str(normal_user.id)), "public")
    db_session.commit()

    for mode in ("overview", "full"):
        response = _public_client(db_session).get(
            f"/api/embeds/{plaintext}/graph/binary?mode={mode}"
        )
        assert response.status_code == 409, response.text
        assert response.json()["detail"]["code"] == "public_graph_restricted"
        assert response.headers["cache-control"] == "private, no-store"
    queued = db_session.exec(
        select(NetworkGraphArtifactRequest).where(NetworkGraphArtifactRequest.token_id == token_id)
    ).all()
    assert queued == []


def test_public_artifact_worker_refuses_a_project_restricted_after_the_request(
    db_session: Session,
    project: Project,
    redis_client,
    monkeypatch,
) -> None:
    plaintext, _, target, _ = _seed_interactive_graph(db_session, project)
    queued = _public_client(db_session).get(f"/api/embeds/{plaintext}/graph/binary?mode=full")
    assert queued.status_code == 202, queued.text
    db_session.commit()
    defined = define_dimension(db_session, project, "release", ["public"])
    restrict_operation(db_session, defined, "entity", target.id, "embed", "public")
    db_session.commit()
    monkeypatch.setattr("backend.workers.runtime.get_session", lambda: nullcontext(db_session))
    monkeypatch.setattr(_ArtifactMonitor, "_persist", lambda *_args: None)
    monkeypatch.setattr(_ArtifactMonitor, "cancel_requested", lambda *_args: False)
    monkeypatch.setattr(_ArtifactMonitor, "cancel_requested_fresh", lambda *_args: False)
    request_id = uuid.UUID(queued.json()["artifact_request"]["id"])

    with (
        branch_worker_scope(db_session),
        pytest.raises(ValueError, match="Graph access changed; request this graph again"),
    ):
        materialize_network_graph_binary_artifact(
            context=RunContext(
                session=db_session,
                upstream={},
                now=datetime.now(timezone.utc),
                partition_key=str(request_id),
            )
        )
    request = db_session.get(NetworkGraphArtifactRequest, request_id)
    assert request.status == "failed"
    assert request.last_error == "ValueError: artifact build failed"
