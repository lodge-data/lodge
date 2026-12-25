"""Queued metrics retain exact signed authority through revocation and delivery."""

import os
import uuid
from contextlib import contextmanager

import pytest
from fastapi import HTTPException
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from backend.core.auth.db_assertions import sign_auth_assertion
from backend.core.middleware.principal_context import AccessPrincipal, principal_scope
from backend.core.middleware.tenant_context import tenant_scope
from backend.core.network.projections import viewer_analysis_authority as authority
from backend.core.ontology.branch_scope import selected_branch_scope
from backend.models.knowledge.entities import Entity
from backend.models.workspaces.network_graph_artifact_requests import NetworkGraphArtifactRequest
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
    NetworkGraphProjectionNode,
)
from backend.tests.integration.access.test_operation_runs_access import _as
from backend.tests.integration.access.test_operation_runs_access import member as member
from backend.tests.support.guest_access import define_dimension, grant_principal

pytestmark = pytest.mark.integration


@pytest.fixture
def job(db_session, project, member):
    entities = [
        Entity(
            project_id=project.id,
            tenant_id=project.tenant_id,
            entity_type="record",
            canonical_name=name,
        )
        for name in ("A", "B")
    ]
    projection = NetworkGraphProjection(
        project_id=project.id,
        tenant_id=project.tenant_id,
        graph_signature="analysis-test",
        layout_algorithm="test",
        node_count=2,
        edge_count=1,
    )
    db_session.add_all([*entities, projection])
    db_session.flush()
    db_session.add_all(
        [
            NetworkGraphProjectionNode(
                projection_id=projection.id,
                tenant_id=project.tenant_id,
                entity_id=entity.id,
                x=0,
                y=0,
                lod_rank=index,
            )
            for index, entity in enumerate(entities)
        ]
    )
    db_session.flush()
    with _as(project, member):
        request = queue(db_session, project, projection)
    return request, projection, [entity.id for entity in entities]


def queue(db_session, project, projection):
    identity = authority.analysis_identity(db_session, projection)
    request = NetworkGraphArtifactRequest(
        project_id=project.id,
        tenant_id=project.tenant_id,
        projection_id=projection.id,
        projection_signature=projection.graph_signature,
        dedupe_key=str(uuid.uuid4()),
        scope_key="__default__",
        variant="analysis",
        space="force",
        filters_json={"_analysis_identity": identity},
    )
    db_session.add(request)
    db_session.flush()
    authority.authorize_analysis(db_session, request, projection)
    return request


@contextmanager
def worker(monkeypatch):
    import backend.workers.access_context as context

    monkeypatch.setattr(context, "_worker_pid", os.getpid())
    with principal_scope(None), context.scheduler_access_scope():
        yield


def rows(identifiers):
    return [
        {
            "entity_id": str(identifier),
            "degree": 1,
            "in_degree": int(index == 1),
            "out_degree": int(index == 0),
            "pagerank": 0.5,
            "betweenness": 0.0,
            "community": 7,
        }
        for index, identifier in enumerate(identifiers)
    ]


def publish(session, request, identifiers, monkeypatch, *, embed=False):
    with worker(monkeypatch):
        context = authority.analysis_context(session, request.id)
        assert context["operation"] == "aggregate" and context["embed"] is embed
        request.status = "running"
        session.add(request)
        session.flush()
        authority.store_analysis_rows(session, request.id, rows(identifiers))
        authority.complete_analysis(
            session,
            request.id,
            {
                "entities": 2,
                "relationships": 1,
                "community_sizes": [{"id": 7, "size": 2}],
            },
        )
    request.status = "succeeded"
    session.add(request)
    session.flush()


def test_exact_metrics_are_private_bounded_and_owner_scoped(
    db_session, project, member, job, monkeypatch
):
    request, _, identifiers = job
    with _as(project, member):
        assert authority.read_analysis(db_session, request.id, identifiers) is None
    publish(db_session, request, identifiers, monkeypatch)
    with _as(project, member):
        result = authority.read_analysis(db_session, request.id, identifiers[:1])
        assert result["summary"] == {
            "entities": 2,
            "relationships": 1,
            "communities_total": 1,
            "entity_types_total": 0,
            "relationship_types_total": 0,
        }
        assert result["metrics"] == rows(identifiers)[:1]
        assert (
            len(authority.read_analysis(db_session, request.id, [identifiers[0]] * 5000)["metrics"])
            == 1
        )
        assert authority.read_analysis_communities(db_session, request.id, limit=1) == {
            "items": [{"id": 7, "size": 2}],
            "total": 1,
            "has_more": False,
        }
        authority.assert_analysis_request_owner(db_session, request)
        with pytest.raises(ValueError):
            authority.read_analysis(db_session, request.id, [identifiers[0]] * 5001)
        with pytest.raises(DBAPIError), db_session.begin_nested():
            db_session.execute(text("SELECT * FROM lodge_private.network_analysis_metrics"))
    with (
        tenant_scope(project.tenant_id),
        principal_scope(AccessPrincipal("user", str(uuid.uuid4()))),
    ):
        assert authority.read_analysis(db_session, request.id, identifiers) is None
        with pytest.raises(HTTPException) as exc:
            authority.assert_analysis_request_owner(db_session, request)
        assert exc.value.status_code == 404
    with _as(project, member), selected_branch_scope(uuid.uuid4()):
        assert authority.read_analysis(db_session, request.id, identifiers) is None


def test_revocation_fingerprint_cannot_be_restored_by_public_cache_edits(
    db_session, project, member, job, monkeypatch
):
    request, projection, identifiers = job
    publish(db_session, request, identifiers, monkeypatch)
    with _as(project, member) as principal:
        before = authority.analysis_identity(db_session, projection)
        keys = define_dimension(db_session, project, "analysis", ["staff"])
        grant_principal(db_session, keys, principal, "staff")
        db_session.execute(
            text("DELETE FROM read_cache_changes WHERE project_id=:p"), {"p": project.id}
        )
        assert authority.analysis_identity(db_session, projection) != before
        assert authority.read_analysis(db_session, request.id, identifiers) is None


@pytest.mark.parametrize("status", ["failed", "cancelled", "running"])
def test_terminal_or_unfinished_jobs_never_disclose_metrics(
    db_session, project, member, job, monkeypatch, status
):
    request, _, identifiers = job
    publish(db_session, request, identifiers, monkeypatch)
    request.status = status
    db_session.add(request)
    db_session.flush()
    with _as(project, member):
        assert authority.read_analysis(db_session, request.id, identifiers) is None
        assert authority.read_analysis_communities(db_session, request.id) is None


def test_editable_request_json_cannot_replace_private_authority(
    db_session, project, member, job, monkeypatch
):
    request, _, identifiers = job
    publish(db_session, request, identifiers, monkeypatch)
    request.filters_json = {"_analysis_identity": "forged", "principal_id": str(member.id)}
    db_session.add(request)
    db_session.flush()
    with _as(project, member):
        assert authority.read_analysis(db_session, request.id, identifiers) is None
        with pytest.raises(HTTPException):
            authority.assert_analysis_request_owner(db_session, request)


def test_signed_batch_cannot_be_substituted(db_session, job, monkeypatch):
    request, _, identifiers = job
    with worker(monkeypatch):
        authority.analysis_context(db_session, request.id)
        request.status = "running"
        db_session.add(request)
        db_session.flush()
        with pytest.raises(PermissionError):
            authority._command(
                db_session,
                request.id,
                "store",
                worker=True,
                data=rows(identifiers),
                generation=str(uuid.uuid4()),
            )
        with pytest.raises(DBAPIError), db_session.begin_nested():
            payload, signature = sign_auth_assertion(
                "lodge-db:network-analysis",
                {
                    "command": "store",
                    "request": str(request.id),
                    "worker": True,
                    "transaction": db_session.scalar(text("SELECT pg_current_xact_id()::text")),
                    "generation": authority._generation(request.id),
                    "data_sha256": "0" * 64,
                },
            )
            db_session.execute(
                text("SELECT lodge_network_analysis_command(:p,:s,:d)"),
                {"p": payload, "s": signature, "d": "[]"},
            )
        authority.store_analysis_rows(db_session, request.id, rows(identifiers))


@pytest.mark.parametrize("kind", ["public_app", "embed"])
def test_public_binding_revocation_refuses_the_private_result(
    db_session, project, job, monkeypatch, kind
):
    from datetime import datetime, timezone

    from backend.models.assets.embed_tokens import AssetEmbedToken
    from backend.models.publishing import PublishedDataset
    from backend.models.workspaces.app import AppWorkspace
    from backend.models.workspaces.app_publications import PublicAppPublication
    from backend.models.workspaces.network import NetworkWorkspace
    from backend.models.workspaces.public_app_access import PublicAppAccessPolicy
    from backend.modules.permissions.disclosure import public_disclosure

    _, projection, identifiers = job
    if kind == "public_app":
        workspace = AppWorkspace(
            project_id=project.id, tenant_id=project.tenant_id, name="Metrics app"
        )
        db_session.add(workspace)
        db_session.flush()
        binding = PublicAppPublication(
            project_id=project.id,
            tenant_id=project.tenant_id,
            app_workspace_id=workspace.id,
            token_hash=uuid.uuid4().hex * 2,
            token_nonce=uuid.uuid4().hex,
            display_name="Metrics",
            revision=1,
            bundle_sha256="a" * 64,
        )
        db_session.add_all(
            [
                binding,
                PublicAppAccessPolicy(
                    project_id=project.id,
                    tenant_id=project.tenant_id,
                    app_workspace_id=workspace.id,
                    mode="link",
                ),
            ]
        )
        principal = AccessPrincipal("public_app", f"public-app:{binding.id}")
    else:
        workspace = NetworkWorkspace(
            project_id=project.id,
            tenant_id=project.tenant_id,
            name="Metrics network",
            source_type="entities",
        )
        db_session.add(workspace)
        db_session.flush()
        publication = PublishedDataset(
            project_id=project.id,
            tenant_id=project.tenant_id,
            source_type="network",
            source_id=workspace.id,
            source_name_at_publish="Metrics",
            published_by=project.owner_id,
            visibility="org",
            label="Metrics",
            payload={"source_kind": "entities"},
        )
        db_session.add(publication)
        db_session.flush()
        binding = AssetEmbedToken(
            tenant_id=project.tenant_id,
            asset_kind="published_dataset",
            asset_id=publication.id,
            token_hash=uuid.uuid4().hex * 2,
            content_mode="interactive_network",
        )
        db_session.add(binding)
        principal = AccessPrincipal("guest", f"embed:{binding.id}")
    db_session.flush()
    with tenant_scope(project.tenant_id), principal_scope(principal), public_disclosure():
        request = queue(db_session, project, projection)
        publish(db_session, request, identifiers, monkeypatch, embed=True)
        assert authority.read_analysis(db_session, request.id, identifiers) is not None
    binding.revoked_at = datetime.now(timezone.utc)
    db_session.add(binding)
    db_session.flush()
    with tenant_scope(project.tenant_id), principal_scope(principal), public_disclosure():
        assert authority.read_analysis(db_session, request.id, identifiers) is None
        with pytest.raises(PermissionError):
            authority.analysis_identity(db_session, projection)


def test_retry_rotates_the_private_publication_generation(
    db_session, project, member, job, monkeypatch
):
    request, projection, identifiers = job
    with worker(monkeypatch):
        authority.analysis_context(db_session, request.id)
    with _as(project, member):
        authority.authorize_analysis(db_session, request, projection)
    request.status = "running"
    db_session.add(request)
    db_session.flush()
    with worker(monkeypatch):
        with pytest.raises(PermissionError):
            authority.store_analysis_rows(db_session, request.id, rows(identifiers))
        authority.analysis_context(db_session, request.id)
        authority.store_analysis_rows(db_session, request.id, rows(identifiers))


def test_unsigned_and_replayed_commands_are_refused(db_session, project, member, job):
    request, _, _ = job
    with _as(project, member):
        payload, signature = sign_auth_assertion(
            "lodge-db:network-analysis",
            {
                "command": "owner",
                "request": str(request.id),
                "worker": False,
                "transaction": db_session.scalar(text("SELECT pg_current_xact_id()::text")),
                **authority._principal_fields(),
            },
        )
        statement = text("SELECT lodge_network_analysis_command(:p,:s,NULL)")
        assert db_session.scalar(statement, {"p": payload, "s": signature}) == {"current": True}
        for invalid in ("0" * 64, signature):
            with pytest.raises(DBAPIError) as exc, db_session.begin_nested():
                db_session.execute(statement, {"p": payload, "s": invalid})
            assert exc.value.orig.pgcode == "42501"


def test_complete_type_and_community_populations_are_paged(
    db_session, project, member, job, monkeypatch
):
    request, _, identifiers = job
    metric_rows = rows(identifiers)
    metric_rows[1]["community"] = 8
    summary = {
        "entities": 2,
        "relationships": 1,
        "community_sizes": [{"id": 7, "size": 1}, {"id": 8, "size": 1}],
        "type_counts": {"record": 1, "other": 1},
        "relationship_type_counts": {"knows": 1},
    }
    with worker(monkeypatch):
        authority.analysis_context(db_session, request.id)
        request.status = "running"
        db_session.add(request)
        db_session.flush()
        authority.store_analysis_rows(db_session, request.id, metric_rows)
        with pytest.raises(DBAPIError), db_session.begin_nested():
            authority.complete_analysis(
                db_session, request.id, {**summary, "type_counts": {"record": 3}}
            )
        authority.complete_analysis(db_session, request.id, summary)
    request.status = "succeeded"
    db_session.add(request)
    db_session.flush()
    with _as(project, member):
        result = authority.read_analysis(db_session, request.id, [])
        assert result["summary"]["entity_types_total"] == 2
        assert "type_counts" not in result["summary"]
        assert authority.read_analysis_types(db_session, request.id, limit=1) == {
            "items": {"other": 1},
            "total": 2,
            "has_more": True,
        }
        assert authority.read_analysis_types(db_session, request.id, offset=1, limit=1) == {
            "items": {"record": 1},
            "total": 2,
            "has_more": False,
        }
        assert authority.read_analysis_communities(db_session, request.id, limit=1) == {
            "items": [{"id": 7, "size": 1}],
            "total": 2,
            "has_more": True,
        }
        assert authority.read_analysis_communities(db_session, request.id, offset=1, limit=1) == {
            "items": [{"id": 8, "size": 1}],
            "total": 2,
            "has_more": False,
        }


def test_analysis_controls_withhold_saved_counts_after_access_changes(
    db_session, project, member, job, monkeypatch
):
    from contextlib import nullcontext

    from backend.api.network import graph_artifact_requests as routes
    from backend.core.auth.base import AuthUser
    from backend.tests.support.guest_access import restrict_operation

    monkeypatch.setattr(routes, "get_session", lambda: nullcontext(db_session))
    user = AuthUser(
        user_id=str(member.id),
        email=member.email,
        display_name=member.display_name,
        tenant_id=project.tenant_id,
    )
    request, _, identifiers = job
    publish(db_session, request, identifiers, monkeypatch)
    request.node_count, request.edge_count = 2, 1
    request.rows_processed, request.rows_total = 2, 2
    request.last_error = "Saved analysis has two source records"
    request.sha256, request.byte_size = "a" * 64, 123
    db_session.add(request)
    db_session.flush()
    with _as(project, member):
        assert authority.assert_analysis_request_owner(db_session, request) is True
        assert (
            routes.get_graph_artifact_request(request.id, user)["artifact_request"]["node_count"]
            == 2
        )
    keys = define_dimension(db_session, project, "analysis-progress", ["allowed"])
    restrict_operation(db_session, keys, "entity", identifiers[0], "read", "allowed")
    with _as(project, member):
        assert authority.assert_analysis_request_owner(db_session, request) is False
        result = routes.get_graph_artifact_request(request.id, user)["artifact_request"]
        assert result["id"] == str(request.id) and result["status"] == "succeeded"
        assert result["stage"] == "access_changed"
        for key in (
            "rows_processed",
            "rows_total",
            "last_error",
            "sha256",
            "byte_size",
            "node_count",
            "edge_count",
        ):
            assert result[key] is None

        cancelled = routes.cancel_graph_artifact_request(request.id, user)["artifact_request"]
        assert cancelled["id"] == str(request.id)
        assert cancelled["node_count"] is None and cancelled["last_error"] is None
