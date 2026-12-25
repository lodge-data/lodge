"""Session lifecycle manager for isolated OpenVSCode processes."""

from __future__ import annotations

import logging
import os
import secrets
import shutil
import signal
import stat
import subprocess
import threading
import time
import uuid
from pathlib import Path

from backend.app_ide_runtime.launcher import (
    RuntimeLimits,
    build_bwrap_command,
    launch_runtime,
)
from backend.app_ide_runtime.manifests import ManifestStore, SessionManifest

logger = logging.getLogger(__name__)


class AppIdeRuntimeManager:
    def __init__(
        self,
        *,
        state_root: Path,
        workspace_root: Path,
        executable_root: Path = Path("/opt/openvscode-server"),
        limits: RuntimeLimits | None = None,
        launch_processes: bool = True,
        max_sessions: int = 8,
    ) -> None:
        if max_sessions < 1 or max_sessions > 64:
            raise ValueError("max_sessions must be between 1 and 64")
        self.store = ManifestStore(state_root)
        self.workspace_root = workspace_root.resolve(strict=True)
        self.executable_root = executable_root.resolve(strict=launch_processes)
        self.limits = limits or RuntimeLimits()
        self.launch_processes = launch_processes
        self.max_sessions = max_sessions
        self._processes: dict[str, subprocess.Popen[bytes]] = {}
        self._starting: set[str] = set()
        self._session_locks: dict[str, threading.Lock] = {}
        self._lock = threading.RLock()

    def _session_lock(self, session_id: str) -> threading.Lock:
        with self._lock:
            return self._session_locks.setdefault(session_id, threading.Lock())

    @staticmethod
    def normalize_session_id(session_id: str) -> str:
        try:
            parsed = uuid.UUID(session_id)
        except (ValueError, AttributeError) as exc:
            raise ValueError("session_id must be a canonical UUID") from exc
        normalized = str(parsed)
        if normalized != session_id:
            raise ValueError("session_id must be a canonical UUID")
        return normalized

    def _source_root(self, source_root: Path) -> Path:
        if source_root.is_symlink():
            raise ValueError("source workspace root cannot be a symlink")
        resolved = source_root.resolve(strict=True)
        if not resolved.is_dir() or not resolved.is_relative_to(self.workspace_root):
            raise ValueError("source workspace must be a directory beneath workspace_root")
        return resolved

    @staticmethod
    def _connection_token(token_path: Path) -> str:
        flags = os.O_NOFOLLOW | os.O_CLOEXEC
        try:
            descriptor = os.open(token_path, os.O_RDONLY | flags)
        except FileNotFoundError:
            token = secrets.token_urlsafe(32)
            descriptor = os.open(
                token_path,
                os.O_WRONLY | os.O_CREAT | os.O_EXCL | flags,
                0o600,
            )
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write(token)
                handle.flush()
                os.fsync(handle.fileno())
            return token
        with os.fdopen(descriptor, "r", encoding="utf-8") as handle:
            metadata = os.fstat(handle.fileno())
            if not stat.S_ISREG(metadata.st_mode) or metadata.st_mode & 0o077:
                raise ValueError("runtime connection token has unsafe permissions")
            token = handle.read(257)
        if not 32 <= len(token) <= 256:
            raise ValueError("runtime connection token is invalid")
        return token

    @staticmethod
    def _wait_for_socket(process: subprocess.Popen[bytes], socket_path: Path) -> None:
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            if process.poll() is not None:
                raise RuntimeError("browser IDE runtime exited during startup")
            try:
                if stat.S_ISSOCK(socket_path.stat().st_mode):
                    return
            except FileNotFoundError:
                pass
            time.sleep(0.05)
        raise RuntimeError("browser IDE runtime did not become ready")

    def ensure_started(self, session_id: str) -> SessionManifest:
        """Launch the runtime described by an API-owned session manifest once."""
        identifier = self.normalize_session_id(session_id)
        with self._session_lock(identifier):
            manifest = self.store.load(identifier)
            if manifest is None or not manifest.active:
                raise ValueError("IDE session is missing, expired, or revoked")
            with self._lock:
                existing = self._processes.get(identifier)
                if existing is not None and existing.poll() is None:
                    return manifest
                running = sum(process.poll() is None for process in self._processes.values())
                if running + len(self._starting) >= self.max_sessions:
                    raise RuntimeError("browser IDE runtime capacity reached")
                self._starting.add(identifier)
            try:
                return self._start_session(identifier, manifest)
            finally:
                with self._lock:
                    self._starting.discard(identifier)

    def _start_session(
        self, identifier: str, manifest: SessionManifest
    ) -> SessionManifest:
        source = self._source_root(Path(manifest.workspace_path))
        runtime_root = self.store.session_dir(identifier) / "runtime"
        if runtime_root.is_symlink() or (runtime_root.exists() and not runtime_root.is_dir()):
            raise ValueError("runtime control path must be a real directory")
        runtime_root.mkdir(mode=0o700, exist_ok=True)
        os.chmod(runtime_root, 0o700)
        state_root = runtime_root / "state"
        if state_root.is_symlink() or (state_root.exists() and not state_root.is_dir()):
            raise ValueError("runtime state path must be a real directory")
        state_root.mkdir(mode=0o700, exist_ok=True)
        state_directories: list[Path] = []
        for name in ("home", "cache", "config", "data"):
            state_directory = state_root / name
            if state_directory.is_symlink() or (
                state_directory.exists() and not state_directory.is_dir()
            ):
                raise ValueError("runtime state entries must be real directories")
            state_directory.mkdir(mode=0o700, exist_ok=True)
            state_directories.append(state_directory)
        if os.geteuid() == 0:
            os.chown(runtime_root, 1000, 1000, follow_symlinks=False)
            os.chown(state_root, 1000, 1000, follow_symlinks=False)
            for state_directory in state_directories:
                os.chown(state_directory, 1000, 1000, follow_symlinks=False)
            for directory, names, _files in os.walk(source):
                os.chown(directory, 1000, 1000)
                for name in names:
                    os.chown(Path(directory) / name, 1000, 1000, follow_symlinks=False)
        socket_path = runtime_root / "server.sock"
        socket_path.unlink(missing_ok=True)
        (runtime_root / "ready.json").unlink(missing_ok=True)
        token_path = runtime_root / "connection-token"
        self._connection_token(token_path)
        if os.geteuid() == 0:
            os.chown(token_path, 1000, 1000, follow_symlinks=False)
        manifest.socket_path = str(socket_path)
        if not self.launch_processes:
            self.store.save(manifest)
            return manifest
        command = build_bwrap_command(
            executable_root=self.executable_root,
            source_root=source,
            control_root=runtime_root,
            session_id=identifier,
            server_base_path=f"/sessions/{identifier}/ide",
            limits=self.limits,
        )
        try:
            process = launch_runtime(
                command,
                limits=self.limits,
                log_path=runtime_root / "runtime.log",
            )
            with self._lock:
                self._processes[identifier] = process
                self._starting.discard(identifier)
            self._wait_for_socket(process, socket_path)
            current = self.store.load(identifier)
            if current is None or not current.active:
                raise ValueError("IDE session authorization expired during startup")
        except Exception:
            try:
                detail = (runtime_root / "runtime.log").read_text(
                    encoding="utf-8", errors="replace"
                )[-2000:]
            except OSError:
                detail = "runtime log unavailable"
            logger.error("Browser IDE runtime failed to start: %s", detail)
            self._terminate_process(identifier)
            raise
        current.process_id = process.pid
        self.store.save(current)
        return current

    def stop_session(self, session_id: str) -> bool:
        identifier = self.normalize_session_id(session_id)
        with self._session_lock(identifier):
            self.store.revoke(identifier)
            self._terminate_process(identifier)
            session_root = self.store.session_dir(identifier)
            if session_root.parent != self.store.root or session_root.is_symlink():
                raise ValueError("refusing to clean unsafe session path")
            if session_root.exists():
                shutil.rmtree(session_root)
            return True

    def _terminate_process(self, session_id: str) -> None:
        with self._lock:
            process = self._processes.pop(session_id, None)
        if process is None or process.poll() is not None:
            return
        try:
            os.killpg(process.pid, signal.SIGTERM)
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid, signal.SIGKILL)
            process.wait(timeout=5)
        except ProcessLookupError:
            pass

    def suspend_session(self, session_id: str) -> bool:
        """Stop volatile runtime state while preserving the API session and workspace."""
        identifier = self.normalize_session_id(session_id)
        with self._session_lock(identifier):
            manifest = self.store.load(identifier)
            self._terminate_process(identifier)
            if manifest is None:
                return False
            runtime_root = self.store.session_dir(identifier) / "runtime"
            for name in ("server.sock", "ready.json"):
                (runtime_root / name).unlink(missing_ok=True)
            manifest.process_id = None
            self.store.save(manifest)
            return True

    def reap(self) -> list[str]:
        stopped: list[str] = []
        identifiers = {child.name for child in self.store.root.iterdir() if child.is_dir()}
        for identifier in sorted(identifiers):
            manifest = self.store.load(identifier)
            with self._lock:
                process = self._processes.get(identifier)
            dead = process is not None and process.poll() is not None
            if manifest is not None and not manifest.active:
                try:
                    self.stop_session(identifier)
                except ValueError:
                    continue
                stopped.append(identifier)
            elif manifest is not None and dead:
                with self._session_lock(identifier):
                    with self._lock:
                        if self._processes.get(identifier) is process:
                            self._processes.pop(identifier, None)
                    runtime_root = self.store.session_dir(identifier) / "runtime"
                    (runtime_root / "server.sock").unlink(missing_ok=True)
                    (runtime_root / "ready.json").unlink(missing_ok=True)
                    manifest.process_id = None
                    self.store.save(manifest)
                    stopped.append(identifier)
        return stopped

    def health(self) -> dict[str, object]:
        manifests = [
            self.store.load(path.name) for path in self.store.root.iterdir() if path.is_dir()
        ]
        active = [manifest for manifest in manifests if manifest is not None and manifest.active]
        with self._lock:
            running = sum(process.poll() is None for process in self._processes.values())
            starting = len(self._starting)
        return {
            "ok": self.executable_root.exists() and shutil.which("bwrap") is not None,
            "active_sessions": len(active),
            "managed_processes": running,
            "max_sessions": self.max_sessions,
            "available_sessions": max(0, self.max_sessions - running - starting),
        }

    def shutdown(self) -> None:
        with self._lock:
            session_ids = list(self._processes)
        for session_id in session_ids:
            self.suspend_session(session_id)


__all__ = ["AppIdeRuntimeManager"]
