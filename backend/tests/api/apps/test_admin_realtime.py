from datetime import datetime, timedelta, timezone

import httpx
import pytest
from fastapi.testclient import TestClient
from sqlmodel import Session, select

from backend.models.audit.logs import AuditLog
from backend.models.communications.realtime_connections import RealtimeConnection
from backend.models.documents.collab_documents import CollabDocument
from backend.models.documents.workspaces import DocumentWorkspace
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind

pytestmark = pytest.mark.usefixtures("async_redis")


class _HTTPResponse:
    def __init__(self, status_code: int = 200) -> None:
        self.status_code = status_code


class _BrokenRedis:
    def ping(self) -> None:
        raise RuntimeError("redis down")


def _patch_hocuspocus_ok(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("httpx.get", lambda *args, **kwargs: _HTTPResponse())


def _document_workspace(db_session: Session, project: Project) -> DocumentWorkspace:
    workspace = DocumentWorkspace(
        tenant_id=project.tenant_id, project_id=project.id, name="Shared draft"
    )
    db_session.add(workspace)
    db_session.flush()
    return workspace


def _collab_document(
    db_session: Session,
    project: Project,
    *,
    doc_key: str = "body",
    ydoc_state: bytes | None = b"\x00\x00",
    materialized_text: str = "Persisted draft",
) -> CollabDocument:
    asset_kind = AssetKind.DOCUMENT_WORKSPACE.value
    asset_id = _document_workspace(db_session, project).id
    collab = CollabDocument(
        project_id=project.id,
        asset_kind=asset_kind,
        asset_id=asset_id,
        doc_key=doc_key,
        hocuspocus_name=f"{project.id}:{asset_kind}:{asset_id}:{doc_key}",
        ydoc_state=ydoc_state,
        materialized_text=materialized_text,
    )
    db_session.add(collab)
    db_session.commit()
    db_session.refresh(collab)
    return collab


def test_admin_realtime_health_reports_all_checks(
    admin_client: TestClient,
    db_session: Session,
    monkeypatch: pytest.MonkeyPatch,
    project: Project,
    redis_client,
) -> None:
    _document_workspace(db_session, project)
    db_session.commit()
    _patch_hocuspocus_ok(monkeypatch)
    monkeypatch.setattr("backend.api.admin_realtime.health.get_redis", lambda: redis_client)

    before = db_session.scalars(
        select(CollabDocument).where(CollabDocument.doc_key == "health")
    ).all()
    res = admin_client.get("/api/admin/realtime/health")
    after = db_session.scalars(
        select(CollabDocument).where(CollabDocument.doc_key == "health")
    ).all()

    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is True
    assert {check["name"] for check in body["checks"]} == {
        "token_issuance",
        "redis",
        "hocuspocus",
        "persistence",
    }
    assert all(check["ok"] is True for check in body["checks"])
    assert len(after) == len(before)


def test_admin_realtime_health_reports_dependency_failures(
    admin_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr("backend.api.admin_realtime.health.get_redis", lambda: _BrokenRedis())

    def _raise_timeout(*args, **kwargs):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr("httpx.get", _raise_timeout)

    res = admin_client.get("/api/admin/realtime/health")

    assert res.status_code == 200
    body = res.json()
    assert body["ok"] is False
    checks = {check["name"]: check for check in body["checks"]}
    assert checks["redis"]["ok"] is False
    assert checks["redis"]["detail"] == "Redis ping failed."
    assert checks["hocuspocus"]["ok"] is False
    assert checks["hocuspocus"]["detail"] == "Hocuspocus health endpoint could not be reached."
    assert "make dev-local-realtime" in checks["hocuspocus"]["action"]
    assert "redis://" not in str(body)
    assert "timed out" not in str(body)


def test_admin_realtime_health_uses_deployed_guidance_for_remote_hocuspocus(
    admin_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    import backend.api.admin_realtime.health as health

    monkeypatch.setattr(
        health.settings,
        "realtime_hocuspocus_health_url",
        "https://realtime.example.test/health",
    )
    monkeypatch.setattr("backend.api.admin_realtime.health.get_redis", lambda: _BrokenRedis())

    def _raise_timeout(*args, **kwargs):
        raise httpx.TimeoutException("timed out")

    monkeypatch.setattr("httpx.get", _raise_timeout)

    res = admin_client.get("/api/admin/realtime/health")

    assert res.status_code == 200
    checks = {check["name"]: check for check in res.json()["checks"]}
    action = checks["hocuspocus"]["action"]
    assert "deployed realtime service" in action
    assert "LODGE_REALTIME_HOCUSPOCUS_HEALTH_URL" in action
    assert "make dev-local-realtime" not in action


def test_admin_realtime_health_requires_admin(
    user_client: TestClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    _patch_hocuspocus_ok(monkeypatch)

    res = user_client.get("/api/admin/realtime/health")

    assert res.status_code == 403


def test_admin_realtime_connection_metrics_and_stale_cleanup(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    collab = _collab_document(db_session, project, ydoc_state=None)
    now = datetime.now(timezone.utc)
    active = RealtimeConnection(
        socket_id="socket-active",
        collab_document_id=collab.id,
        project_id=project.id,
        tenant_id=collab.tenant_id,
        asset_kind=collab.asset_kind,
        asset_id=collab.asset_id,
        doc_key=collab.doc_key,
        connected_at=now,
        last_seen_at=now,
    )
    stale = RealtimeConnection(
        socket_id="socket-stale",
        collab_document_id=collab.id,
        project_id=project.id,
        tenant_id=collab.tenant_id,
        asset_kind=collab.asset_kind,
        asset_id=collab.asset_id,
        doc_key=collab.doc_key,
        connected_at=now - timedelta(minutes=10),
        last_seen_at=now - timedelta(minutes=10),
    )
    db_session.add(active)
    db_session.add(stale)
    db_session.commit()

    metrics = admin_client.get("/api/admin/realtime/connections/metrics")

    assert metrics.status_code == 200, metrics.text
    body = metrics.json()
    assert body["active_connections"] == 1
    assert body["by_project"] == [
        {
            "tenant_id": str(project.tenant_id),
            "project_id": str(project.id),
            "project_name": project.name,
            "active_connections": 1,
        }
    ]

    cleanup = admin_client.post("/api/admin/realtime/connections/cleanup-stale")

    assert cleanup.status_code == 200, cleanup.text
    assert cleanup.json()["cleaned"] == 1
    db_session.refresh(active)
    db_session.refresh(stale)
    assert active.disconnected_at is None
    assert stale.disconnected_at is not None
    assert stale.disconnect_reason == "stale_cleanup"
    audit = db_session.scalars(
        select(AuditLog).where(AuditLog.event_type == "admin.realtime.connections.cleanup_stale")
    ).one()
    assert audit.details["cleaned"] == 1


def test_admin_realtime_connection_metrics_requires_admin(
    user_client: TestClient,
) -> None:
    res = user_client.get("/api/admin/realtime/connections/metrics")

    assert res.status_code == 403


def test_admin_collab_state_audit_reports_empty_ydoc_with_text(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    risky = _collab_document(db_session, project)
    _collab_document(db_session, project, ydoc_state=None)
    _collab_document(db_session, project, ydoc_state=b"\x01\x02")
    _collab_document(db_session, project, materialized_text="")

    res = admin_client.get("/api/admin/realtime/collab-state/audit")

    assert res.status_code == 200
    body = res.json()
    assert body["issue_type"] == "empty_ydoc_state_with_materialized_text"
    assert body["total"] == 1
    assert body["issues"][0]["collab_document_id"] == str(risky.id)
    assert body["issues"][0]["project_name"] == project.name
    assert body["issues"][0]["asset_display_name"] == "Shared draft"
    assert body["issues"][0]["materialized_text_length"] == len("Persisted draft")
    assert body["issues"][0]["ydoc_state_bytes"] == 2
    assert "Persisted draft" not in str(body)


def test_admin_collab_state_repair_dry_run_does_not_mutate(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    risky = _collab_document(db_session, project)

    res = admin_client.post(
        "/api/admin/realtime/collab-state/repair-empty-ydoc",
        json={"collab_document_ids": [str(risky.id)], "dry_run": True},
    )

    assert res.status_code == 200
    assert res.json()["repaired"] == [str(risky.id)]
    db_session.refresh(risky)
    assert risky.ydoc_state == b"\x00\x00"


def test_admin_collab_state_repair_clears_empty_ydoc_and_audits(
    admin_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    risky = _collab_document(db_session, project)
    safe = _collab_document(db_session, project, ydoc_state=b"\x01\x02")

    res = admin_client.post(
        "/api/admin/realtime/collab-state/repair-empty-ydoc",
        json={
            "collab_document_ids": [str(risky.id), str(safe.id)],
            "dry_run": False,
        },
    )

    assert res.status_code == 200
    assert res.json()["repaired"] == [str(risky.id)]
    assert res.json()["skipped"] == [str(safe.id)]
    db_session.refresh(risky)
    db_session.refresh(safe)
    assert risky.ydoc_state is None
    assert safe.ydoc_state == b"\x01\x02"

    audit = db_session.scalars(
        select(AuditLog).where(
            AuditLog.event_type == "admin.realtime.collab_state.repair_empty_ydoc"
        )
    ).one()
    assert audit.outcome == "success"
    assert audit.details["repaired_count"] == 1
    assert audit.details["skipped_count"] == 1
    assert audit.details["repaired_ids"] == [str(risky.id)]


def test_collab_state_audit_requires_admin(
    user_client: TestClient,
    db_session: Session,
    project: Project,
) -> None:
    _collab_document(db_session, project)

    res = user_client.get("/api/admin/realtime/collab-state/audit")

    assert res.status_code == 403
