"""An upload's blocking storage work must not stop unrelated API requests."""

from __future__ import annotations

import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event
from unittest.mock import Mock

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from backend.api.files import upload
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id, tenant_scope
from backend.models.file_asset import FileAsset


@pytest.mark.parametrize("payload", [b"data", b"x" * (2 * 1024 * 1024)], ids=["memory", "spooled"])
def test_upload_does_not_block_the_event_loop(monkeypatch, payload):
    project_id, tenant_id, actor_id = uuid.uuid4(), uuid.uuid4(), uuid.uuid4()
    user = AuthUser(user_id=str(actor_id), email="u@example.test", display_name="User")
    session = Mock()
    session.get.return_value = Mock(tenant_id=tenant_id)

    @contextmanager
    def get_session():
        yield session

    monkeypatch.setattr(upload, "get_session", get_session)
    for name in (
        "verify_file_creation",
        "verify_project_irb_active",
        "verify_project_export_controls",
    ):
        monkeypatch.setattr(upload, name, Mock())
    monkeypatch.setattr(upload, "parse_actor", lambda _user: actor_id)
    entered, release = Event(), Event()
    received = []

    def store(_session, **values):
        received.append((values, get_tenant_id()))
        entered.set()
        assert release.wait(5), "The test must release its stalled storage call"
        return FileAsset(
            id=uuid.uuid4(),
            project_id=project_id,
            tenant_id=tenant_id,
            name=values["name"],
            filename=values["filename"],
            size_bytes=len(values["data"]),
            content_type=values["content_type"],
            blob_key="file/test",
        )

    monkeypatch.setattr(upload, "create_file_asset", store)
    app = FastAPI()
    app.include_router(upload.router)
    app.dependency_overrides[upload.get_current_user] = lambda: user

    @app.middleware("http")
    async def tenant_context(request, call_next):
        with tenant_scope(tenant_id):
            return await call_next(request)

    @app.get("/responsive")
    async def responsive():
        return {"responsive": True}

    # One TestClient lifespan shares one event loop between both requests.
    # Separate clients would hide an event-loop-blocking handler.
    with TestClient(app) as client, ThreadPoolExecutor(max_workers=2) as requests:
        sending = requests.submit(
            client.post,
            "/upload",
            params={"project_id": str(project_id)},
            files={"file": ("attachment.bin", payload, "application/octet-stream")},
        )
        try:
            assert entered.wait(5), "The real upload handler never reached storage"
            probe = requests.submit(client.get, "/responsive").result(timeout=1)
            assert probe.status_code == 200
            assert probe.json() == {"responsive": True}
            assert not sending.done(), "The upload should still be held in storage"
        finally:
            release.set()
        response = sending.result(timeout=5)
    assert response.status_code == 200, response.text
    assert response.json()["size_bytes"] == len(payload)
    assert response.json()["has_blob"]
    values, inherited_tenant = received[0]
    assert values["data"] == payload
    assert values["project_id"] == project_id
    assert values["tenant_id"] == inherited_tenant == tenant_id
    assert values["created_by"] == actor_id
    session.commit.assert_called_once()
