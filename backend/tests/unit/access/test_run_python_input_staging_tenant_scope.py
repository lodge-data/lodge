"""stage_conversation_inputs must scope storage reads to the project tenant.

The agent loop runs detached from the HTTP request, so the auth-stamped
tenant contextvar is unset when execute_shell stages chat attachments.
The fail-closed TenantScopedBackend then refuses every download and the
conversation can never read its own attachments
("Could not stage chat attachment ... from object storage").

These tests run staging against a real TenantScopedBackend over a local
filesystem backend with NO ambient tenant context, exactly like the agent
loop, and assert the download succeeds under the project's tenant prefix.
"""

from __future__ import annotations

import tempfile
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest

from backend.core.agent.run_python import input_staging
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import get_tenant_id
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.object_storage.local import LocalFilesystemBackend
from backend.modules.object_storage.tenant_scoped import TenantScopedBackend

pytestmark = pytest.mark.unit

TENANT_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")
PROJECT_ID = uuid.uuid4()
CONVERSATION_ID = uuid.uuid4()
ASSET_ID = uuid.uuid4()
BLOB_KEY = f"files/{PROJECT_ID}/{ASSET_ID}.bin"
BLOB_BYTES = b"<html>attachment payload</html>"


class _FakeSession:
    """Just enough session for _asset_blob_location's session.get."""

    def __init__(self, file_asset: FileAsset) -> None:
        self._file_asset = file_asset

    def get(self, model, asset_id):
        if model is Project:
            return SimpleNamespace(id=PROJECT_ID, tenant_id=TENANT_ID)
        assert model is FileAsset
        assert asset_id == ASSET_ID
        return self._file_asset

    def __enter__(self):
        return self

    def __exit__(self, *_):
        return False

    def scalars(self, *_args, **_kwargs):
        return SimpleNamespace(all=lambda: [])

    def commit(self):
        pass


@pytest.fixture
def scoped_storage():
    with tempfile.TemporaryDirectory() as tmp:
        inner = LocalFilesystemBackend(tmp, signing_secret="test-signing-secret-32-chars")
        # Seed the blob at the tenant-prefixed key, the way the
        # authenticated upload path stores it.
        inner.put(f"tenants/{TENANT_ID}/{BLOB_KEY}", BLOB_BYTES)
        yield TenantScopedBackend(inner)


@pytest.fixture
def staging_env(monkeypatch, scoped_storage):
    file_asset = FileAsset(
        id=ASSET_ID,
        filename="attachment.html",
        blob_key=BLOB_KEY,
        size_bytes=len(BLOB_BYTES),
        content_type="text/html",
    )
    session = _FakeSession(file_asset)
    monkeypatch.setattr(input_staging, "get_object_storage", lambda: scoped_storage)
    monkeypatch.setattr(
        input_staging,
        "agent_principal",
        lambda *_args: AuthUser(
            user_id=str(uuid.uuid4()), email="person@example.test", display_name="Person"
        ),
    )
    monkeypatch.setattr(
        input_staging,
        "resolve_project_authz",
        lambda *_args: SimpleNamespace(capabilities=frozenset({"asset.read.content"})),
    )
    monkeypatch.setattr(
        input_staging,
        "_stageable_assets",
        lambda _s, _project, assets: {
            (asset["asset_kind"], uuid.UUID(asset["asset_id"])) for asset in assets
        },
    )
    monkeypatch.setattr(
        input_staging,
        "load_agent_project_assets",
        lambda _session, **_kwargs: [
            {
                "asset_id": str(ASSET_ID),
                "asset_kind": AssetKind.FILE.value,
                "display_name": "attachment.html",
            }
        ],
    )
    return lambda workdir: input_staging.stage_conversation_inputs(
        session_factory=lambda: session,
        project_id=PROJECT_ID,
        user_or_id=uuid.uuid4(),
        conversation_id=CONVERSATION_ID,
        workdir=workdir,
    )


def test_stages_attachment_without_ambient_tenant_context(staging_env, tmp_path: Path) -> None:
    assert get_tenant_id() is None
    workdir = tmp_path / "session"
    (workdir / "inputs").mkdir(parents=True)

    staged = staging_env(workdir)

    assert [entry["path"] for entry in staged] == ["inputs/attachment.html"]
    assert (workdir / "inputs" / "attachment.html").read_bytes() == BLOB_BYTES
    assert get_tenant_id() is None
