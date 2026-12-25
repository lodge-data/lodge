"""Unix-socket boundary between the unprivileged gateway and runtime launcher."""

from __future__ import annotations

import json
import socket
import uuid
from pathlib import Path

from backend.app_ide_runtime.manifests import ManifestStore, SessionManifest


class RuntimeControlClient:
    def __init__(self, *, state_root: Path, socket_path: Path) -> None:
        self.store = ManifestStore(state_root)
        self.socket_path = socket_path

    @staticmethod
    def normalize_session_id(session_id: str) -> str:
        normalized = str(uuid.UUID(session_id))
        if normalized != session_id:
            raise ValueError("session_id must be a canonical UUID")
        return normalized

    def _request(self, action: str, session_id: str | None = None) -> dict[str, object]:
        request: dict[str, object] = {"action": action}
        if session_id is not None:
            request["session_id"] = self.normalize_session_id(session_id)
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
            client.settimeout(12)
            client.connect(str(self.socket_path))
            client.sendall(json.dumps(request, separators=(",", ":")).encode() + b"\n")
            response = b""
            while not response.endswith(b"\n"):
                chunk = client.recv(4096)
                if not chunk:
                    break
                response += chunk
                if len(response) > 64 * 1024:
                    raise RuntimeError("runtime control response exceeded its limit")
        payload = json.loads(response)
        if not isinstance(payload, dict) or payload.get("ok") is not True:
            raise RuntimeError("browser IDE runtime unavailable")
        return payload

    def ensure_started(self, session_id: str) -> SessionManifest:
        self._request("start", session_id)
        manifest = self.store.load(session_id)
        if manifest is None or not manifest.active:
            raise RuntimeError("browser IDE runtime unavailable")
        return manifest

    def health(self) -> dict[str, object]:
        payload = self._request("health")
        health = payload.get("health")
        return health if isinstance(health, dict) else {"ok": False}

    def shutdown(self) -> None:
        return None


__all__ = ["RuntimeControlClient"]
