from __future__ import annotations

import json
import secrets
import uuid
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from backend.app_ide_runtime.manager import AppIdeRuntimeManager
from backend.app_ide_runtime.manifests import token_digest


@dataclass(frozen=True)
class ApiSessionGrant:
    session_id: str
    fragment_token: str
    bootstrap_url: str
    expires_at: datetime


@pytest.fixture
def runtime_manager(tmp_path: Path) -> AppIdeRuntimeManager:
    shared_root = tmp_path / "app-ide-sessions"
    shared_root.mkdir()
    executable_root = tmp_path / "openvscode"
    executable_root.mkdir()
    return AppIdeRuntimeManager(
        state_root=shared_root,
        workspace_root=shared_root,
        executable_root=executable_root,
        launch_processes=False,
    )


@pytest.fixture
def api_session(runtime_manager: AppIdeRuntimeManager):
    def create(
        *,
        session_id: str | None = None,
        workspace_path: Path | None = None,
        now: datetime | None = None,
        ttl: timedelta = timedelta(hours=2),
        revoked: bool = False,
        metadata: dict[str, object] | None = None,
    ) -> ApiSessionGrant:
        identifier = session_id or str(uuid.uuid4())
        created = now or datetime.now(timezone.utc)
        expires = created + ttl
        fragment_token = secrets.token_urlsafe(32)
        session_root = runtime_manager.store.session_dir(identifier)
        session_root.mkdir(mode=0o700)
        workspace = workspace_path or session_root / "workspace"
        if workspace_path is None:
            workspace.mkdir()
            (workspace / "src").mkdir()
            (workspace / "src" / "main.tsx").write_text("export default null;", encoding="utf-8")
        payload: dict[str, object] = {
            "schema": "lodge.app-ide-session.v1",
            "id": identifier,
            "exchange_token_hash": token_digest(fragment_token),
            "workspace_path": str(workspace),
            "expires_at": expires.isoformat(),
            "revoked": revoked,
            "workspace_id": "workspace-id",
            "requested_workspace_id": "requested-workspace-id",
            "project_id": "project-id",
            "project_branch_id": None,
            "user_id": "user-id",
            "workspace_revision": 3,
            "created_at": created.isoformat(),
            "exchange_consumed": False,
        }
        payload.update(metadata or {})
        runtime_manager.store.manifest_path(identifier).write_text(
            json.dumps(payload), encoding="utf-8"
        )
        return ApiSessionGrant(
            session_id=identifier,
            fragment_token=fragment_token,
            bootstrap_url=f"/sessions/{identifier}/#exchange_token={fragment_token}",
            expires_at=expires,
        )

    return create
