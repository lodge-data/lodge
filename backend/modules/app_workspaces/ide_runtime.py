"""Shared governed OpenVSCode session publication, leases and filesystem boundaries."""

from __future__ import annotations

import hashlib
import os
import secrets
import stat
import uuid
from collections.abc import Callable
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote, urlsplit, urlunsplit

from sqlmodel import Session

from backend.app_ide_runtime.manifests import ManifestStore
from backend.config import settings
from backend.models.workspaces.app_ide import AppIdeSession
from backend.modules.app_workspaces.ide_filesystem import AppIdeFilesystemError, session_directory

MANIFEST_SCHEMA = "lodge.app-ide-session.v1"


class AppIdeSessionError(ValueError):
    """Base error surfaced by the governed session API."""


class AppIdeSessionNotFound(AppIdeSessionError):
    pass


class AppIdeSessionExpired(AppIdeSessionError):
    pass


class AppIdeSessionStartError(AppIdeSessionError):
    pass


class AppIdeRuntimeUnavailable(AppIdeSessionError):
    pass


class AppIdeRuntimeTimeout(AppIdeRuntimeUnavailable):
    pass


def publish_session(
    session: Session,
    row: AppIdeSession,
    *,
    materialize: Callable[[], object],
    previous: list[AppIdeSession],
) -> str:
    """Publish a fresh runtime generation, then revoke the actor's older generations."""

    _validate_public_origin()
    now = datetime.now(timezone.utc)
    raw_token = secrets.token_urlsafe(32)
    row.exchange_token_hash = _token_hash(raw_token)
    row.workspace_path = str(session_directory(settings.app_ide_shared_root, row.id) / "workspace")
    session.add(row)
    session.flush()
    try:
        materialize()
        _write_manifest(row, revoked=False)
    except (AppIdeFilesystemError, OSError, ValueError) as exc:
        row.status = "failed"
        row.sync_status = "failed"
        row.sync_message = str(exc)
        session.add(row)
        session.flush()
        raise AppIdeSessionStartError("Unable to prepare the editor session") from exc
    for active in previous:
        _revoke_manifest_if_present(active)
        _stop_row(active, now=now)
        session.add(active)
    session.flush()
    return _launch_url(row.id, raw_token)


def _stop_row(row: AppIdeSession, *, now: datetime) -> None:
    row.status = "stopped"
    row.sync_status = "stopped"
    row.stopped_at = now


def _write_manifest(
    row: AppIdeSession,
    *,
    revoked: bool,
    authorization_time: datetime | None = None,
) -> None:
    workspace_path = _validated_workspace_path(row)
    fields: dict[str, object] = {
        "schema": MANIFEST_SCHEMA,
        "exchange_token_hash": row.exchange_token_hash,
        "workspace_path": str(workspace_path),
        "expires_at": _aware(row.expires_at).isoformat(),
        "authorization_expires_at": (
            (authorization_time or datetime.now(timezone.utc))
            + timedelta(seconds=_authorization_lease_seconds())
        ).isoformat(),
        "revoked": revoked,
        "workspace_id": str(row.workspace_id or row.model_id),
        "requested_workspace_id": str(row.requested_workspace_id),
        "project_id": str(row.project_id),
        "project_branch_id": (
            str(row.project_branch_id) if row.project_branch_id is not None else None
        ),
        "user_id": str(row.created_by),
        "workspace_revision": row.workspace_revision,
        "created_at": _aware(row.created_at).isoformat(),
        "parent_origin": row.parent_origin,
    }
    try:
        ManifestStore(Path(settings.app_ide_shared_root)).update_api_fields(str(row.id), fields)
    except (OSError, TypeError, ValueError) as exc:
        raise AppIdeFilesystemError("Unable to update the IDE runtime manifest") from exc


def _revoke_manifest_if_present(row: AppIdeSession) -> None:
    session_path = _validated_session_path(row)
    if session_path is None:
        return
    try:
        ManifestStore(Path(settings.app_ide_shared_root)).update_api_fields(
            str(row.id), {"revoked": True}
        )
    except (OSError, TypeError, ValueError) as exc:
        raise AppIdeFilesystemError("Unable to revoke the IDE runtime manifest") from exc


def _validated_workspace_path(row: AppIdeSession) -> Path:
    session_path = _validated_session_path(row)
    if session_path is None:
        raise AppIdeFilesystemError("IDE session workspace is unavailable")
    expected = session_path / "workspace"
    try:
        root_device = os.stat(session_path.parent, follow_symlinks=False).st_dev
        metadata = os.stat(expected, follow_symlinks=False)
        if not stat.S_ISDIR(metadata.st_mode) or metadata.st_dev != root_device:
            raise AppIdeFilesystemError(
                "IDE session workspace must remain on its governed filesystem"
            )
    except OSError as exc:
        raise AppIdeFilesystemError("IDE session workspace is unavailable") from exc
    return expected


def _validated_session_path(row: AppIdeSession) -> Path | None:
    expected = session_directory(settings.app_ide_shared_root, row.id) / "workspace"
    configured = Path(row.workspace_path).expanduser().absolute()
    if configured != expected:
        raise AppIdeFilesystemError("IDE session workspace path does not match its governed root")
    root = expected.parent.parent
    try:
        root_device = os.stat(root, follow_symlinks=False).st_dev
        metadata = os.stat(expected.parent, follow_symlinks=False)
        if not stat.S_ISDIR(metadata.st_mode) or metadata.st_dev != root_device:
            raise AppIdeFilesystemError(
                "IDE session workspace must remain on its governed filesystem"
            )
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AppIdeFilesystemError("IDE session workspace is unavailable") from exc
    return expected.parent


def _launch_url(session_id: uuid.UUID, raw_token: str) -> str:
    parsed = _validate_public_origin()
    base_path = parsed.path.rstrip("/")
    path = f"{base_path}/sessions/{session_id}/"
    fragment = f"exchange_token={quote(raw_token, safe='')}"
    return urlunsplit((parsed.scheme, parsed.netloc, path, "", fragment))


def _validate_public_origin():
    parsed = urlsplit(settings.app_ide_public_origin.strip())
    if parsed.scheme not in {"http", "https"} or not parsed.netloc:
        raise AppIdeSessionStartError("App IDE public origin must be an absolute HTTP(S) URL")
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise AppIdeSessionStartError("App IDE public origin must not contain credentials or query")
    if parsed.scheme == "http" and parsed.hostname not in {"localhost", "127.0.0.1", "::1"}:
        raise AppIdeSessionStartError("App IDE public origin requires HTTPS outside loopback")
    return parsed


def _token_hash(raw_token: str) -> str:
    return hashlib.sha256(raw_token.encode("utf-8")).hexdigest()


def _session_ttl_seconds() -> int:
    value = settings.app_ide_session_ttl_seconds
    if not 60 <= value <= 24 * 60 * 60:
        raise AppIdeSessionStartError("App IDE session TTL must be between 60s and 24h")
    return value


def _authorization_lease_seconds() -> int:
    value = settings.app_ide_authorization_lease_seconds
    if not 30 <= value <= 5 * 60:
        raise AppIdeSessionStartError("App IDE authorization lease must be between 30s and 5m")
    return value


def _aware(value: datetime) -> datetime:
    return value if value.tzinfo is not None else value.replace(tzinfo=timezone.utc)
