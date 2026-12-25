"""Durable, fail-closed session manifests for browser IDE runtimes."""

from __future__ import annotations

import fcntl
import hashlib
import hmac
import json
import os
import secrets
import threading
import uuid
from contextlib import contextmanager
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, cast


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


@dataclass
class SessionManifest:
    schema: str
    id: str
    exchange_token_hash: str
    workspace_path: str
    expires_at: str
    revoked: bool
    authorization_expires_at: str | None = None
    workspace_id: str | None = None
    requested_workspace_id: str | None = None
    project_id: str | None = None
    project_branch_id: str | None = None
    user_id: str | None = None
    workspace_revision: int | None = None
    socket_path: str = ""
    process_id: int | None = None
    cookie_token_hash: str | None = None
    cookie_exchange_token_hash: str | None = None
    exchange_consumed: bool = False
    created_at: str = ""
    revoked_at: str | None = None
    # The verified tenant custom domain allowed to frame this session, set by
    # the API. None means the gateway's configured Lodge parent origin.
    parent_origin: str | None = None

    @property
    def expired(self) -> bool:
        expires = datetime.fromisoformat(self.expires_at)
        if expires.tzinfo is None:
            expires = expires.replace(tzinfo=timezone.utc)
        return expires <= datetime.now(timezone.utc)

    @property
    def active(self) -> bool:
        if self.revoked or self.revoked_at is not None or self.expired:
            return False
        if self.authorization_expires_at is None:
            return True
        authorization_expiry = datetime.fromisoformat(self.authorization_expires_at)
        if authorization_expiry.tzinfo is None:
            authorization_expiry = authorization_expiry.replace(tzinfo=timezone.utc)
        return authorization_expiry > datetime.now(timezone.utc)


class ManifestStore:
    """Atomic JSON manifests; raw browser credentials are never persisted."""

    def __init__(self, root: Path) -> None:
        self.root = root.resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.root, 0o700)
        self._lock = threading.RLock()

    def session_dir(self, session_id: str) -> Path:
        return self.root / session_id

    def manifest_path(self, session_id: str) -> Path:
        return self.session_dir(session_id) / "manifest.json"

    @staticmethod
    def _validate_session_id(session_id: str) -> None:
        try:
            if str(uuid.UUID(session_id)) != session_id:
                raise ValueError
        except (AttributeError, ValueError) as exc:
            raise ValueError("session_id must be a canonical UUID") from exc

    @contextmanager
    def _session_lock(self, session_id: str, *, exclusive: bool):
        self._validate_session_id(session_id)
        path = self.root / f".{session_id}.lock"
        descriptor = os.open(path, os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH)
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
            os.close(descriptor)

    def _load_payload(self, session_id: str) -> dict[str, object] | None:
        try:
            payload = json.loads(self.manifest_path(session_id).read_text(encoding="utf-8"))
        except (FileNotFoundError, OSError, ValueError, TypeError, json.JSONDecodeError):
            return None
        return payload if isinstance(payload, dict) else None

    def _load(self, session_id: str) -> SessionManifest | None:
        payload = self._load_payload(session_id)
        if payload is None:
            return None
        fields = SessionManifest.__dataclass_fields__
        try:
            values = {key: value for key, value in payload.items() if key in fields}
            manifest = SessionManifest(**cast(Any, values))
        except (ValueError, TypeError):
            return None
        try:
            if manifest.schema != "lodge.app-ide-session.v1" or manifest.id != session_id:
                return None
            if not manifest.socket_path:
                manifest.socket_path = str(self.session_dir(session_id) / "runtime" / "server.sock")
            _ = manifest.expired
            _ = manifest.active
        except (TypeError, ValueError):
            return None
        return manifest

    def load(self, session_id: str) -> SessionManifest | None:
        # Do not create persistent lock files for random unauthenticated UUIDs.
        if not self.manifest_path(session_id).is_file():
            return None
        with self._lock:
            with self._session_lock(session_id, exclusive=False):
                return self._load(session_id)

    def _write_payload(self, session_id: str, payload: dict[str, object]) -> None:
        directory = self.session_dir(session_id)
        directory.mkdir(mode=0o700, parents=False, exist_ok=True)
        path = self.manifest_path(session_id)
        owner: tuple[int, int] | None = None
        if path.exists():
            stat = path.stat()
            owner = (stat.st_uid, stat.st_gid)
        temporary = directory / f".manifest.{os.getpid()}.{secrets.token_hex(8)}.tmp"
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":"))
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        try:
            if owner is not None and os.geteuid() == 0:
                os.fchown(descriptor, *owner)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(encoded)
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)

    def _save(self, manifest: SessionManifest) -> None:
        payload: dict[str, object] = asdict(manifest)
        existing = self._load_payload(manifest.id)
        if existing is not None:
            manifest.revoked = (
                bool(existing.get("revoked"))
                or existing.get("revoked_at") is not None
                or manifest.revoked
            )
            if existing.get("revoked_at") is not None:
                manifest.revoked_at = str(existing["revoked_at"])
            payload = asdict(manifest)
            runtime_fields = {
                "cookie_token_hash",
                "cookie_exchange_token_hash",
                "exchange_consumed",
                "process_id",
                "revoked",
                "revoked_at",
                "socket_path",
            }
            existing.update({key: payload[key] for key in runtime_fields})
            payload = existing
        self._write_payload(manifest.id, payload)

    def save(self, manifest: SessionManifest) -> None:
        with self._lock:
            with self._session_lock(manifest.id, exclusive=True):
                self._save(manifest)

    def update_api_fields(self, session_id: str, fields: dict[str, object]) -> None:
        """Atomically merge API-owned fields without losing gateway state."""
        runtime_fields = {
            "cookie_token_hash",
            "cookie_exchange_token_hash",
            "exchange_consumed",
            "process_id",
            "revoked_at",
            "socket_path",
        }
        if runtime_fields.intersection(fields):
            raise ValueError("API update contains runtime-owned fields")
        with self._lock:
            with self._session_lock(session_id, exclusive=True):
                existing = self._load_payload(session_id) or {}
                if existing.get("revoked") is True or existing.get("revoked_at") is not None:
                    fields = {**fields, "revoked": True}
                existing.update(fields)
                existing["id"] = session_id
                self._write_payload(session_id, existing)

    def exchange(self, session_id: str, fragment_token: str, cookie_token: str) -> bool:
        with self._lock:
            with self._session_lock(session_id, exclusive=True):
                manifest = self._load(session_id)
                if manifest is None or not manifest.active or manifest.exchange_consumed:
                    return False
                if not hmac.compare_digest(
                    manifest.exchange_token_hash, token_digest(fragment_token)
                ):
                    return False
                manifest.exchange_consumed = True
                manifest.cookie_token_hash = token_digest(cookie_token)
                manifest.cookie_exchange_token_hash = manifest.exchange_token_hash
                self._save(manifest)
                return True

    def validate_exchange(self, session_id: str, fragment_token: str) -> bool:
        """Check a one-time exchange credential without consuming it."""

        with self._lock:
            with self._session_lock(session_id, exclusive=False):
                manifest = self._load(session_id)
                return bool(
                    manifest is not None
                    and manifest.active
                    and not manifest.exchange_consumed
                    and hmac.compare_digest(
                        manifest.exchange_token_hash, token_digest(fragment_token)
                    )
                )

    def authorize_cookie(self, session_id: str, cookie_token: str | None) -> bool:
        with self._lock:
            with self._session_lock(session_id, exclusive=False):
                manifest = self._load(session_id)
                if manifest is None or not manifest.active or not cookie_token:
                    return False
                if manifest.cookie_token_hash is None:
                    return False
                if manifest.cookie_exchange_token_hash != manifest.exchange_token_hash:
                    return False
                return hmac.compare_digest(manifest.cookie_token_hash, token_digest(cookie_token))

    def revoke(self, session_id: str, *, when: datetime | None = None) -> SessionManifest | None:
        with self._lock:
            with self._session_lock(session_id, exclusive=True):
                manifest = self._load(session_id)
                if manifest is None:
                    return None
                if manifest.revoked_at is None:
                    manifest.revoked = True
                    manifest.revoked_at = (when or datetime.now(timezone.utc)).isoformat()
                    self._save(manifest)
                return manifest


__all__ = ["ManifestStore", "SessionManifest", "token_digest"]
