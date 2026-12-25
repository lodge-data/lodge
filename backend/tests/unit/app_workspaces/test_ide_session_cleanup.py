"""Regression coverage for stale browser IDE session cleanup."""

import json
from types import SimpleNamespace
from typing import cast
from uuid import uuid4

import pytest

from backend.app_ide_runtime.manifests import ManifestStore
from backend.config import settings
from backend.models.workspaces.app_ide import AppIdeSession
from backend.modules.app_workspaces import ide_sessions
from backend.modules.app_workspaces.ide_filesystem import AppIdeFilesystemError


def _row(shared_root, session_id=None) -> AppIdeSession:
    session_id = session_id or uuid4()
    return cast(
        AppIdeSession,
        SimpleNamespace(
            id=session_id,
            workspace_path=str(shared_root / str(session_id) / "workspace"),
        ),
    )


def test_missing_stale_session_directory_does_not_block_replacement(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "app_ide_shared_root", str(tmp_path))

    ide_sessions._revoke_manifest_if_present(_row(tmp_path))


def test_stale_session_manifest_is_revoked_when_workspace_is_missing(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "app_ide_shared_root", str(tmp_path))
    row = _row(tmp_path)
    store = ManifestStore(tmp_path)
    store.update_api_fields(str(row.id), {"schema": "stale", "revoked": False})

    ide_sessions._revoke_manifest_if_present(row)

    payload = json.loads(store.manifest_path(str(row.id)).read_text(encoding="utf-8"))
    assert payload["revoked"] is True


def test_stale_session_cleanup_rejects_path_outside_governed_root(tmp_path, monkeypatch) -> None:
    monkeypatch.setattr(settings, "app_ide_shared_root", str(tmp_path))
    row = _row(tmp_path)
    row.workspace_path = str(tmp_path / "other" / "workspace")

    with pytest.raises(AppIdeFilesystemError, match="does not match"):
        ide_sessions._revoke_manifest_if_present(row)
