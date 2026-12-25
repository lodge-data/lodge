"""Descriptor-safe control handoff between the API and browser IDE extension."""

from __future__ import annotations

import json
import os
import secrets
import stat
import time
import uuid
from datetime import datetime, timezone
from pathlib import Path


class AppIdeFilesystemError(ValueError):
    """The runtime tree cannot be safely represented by an app workspace."""


class AppIdeFlushTimeout(AppIdeFilesystemError):
    """The IDE did not acknowledge a dirty-buffer flush before its deadline."""


SAVE_REQUEST_SCHEMA = "lodge.app-ide-save-request.v1"
SAVE_ACK_SCHEMA = "lodge.app-ide-save-ack.v1"
READY_SCHEMA = "lodge.app-ide-ready.v1"


def request_editor_flush(
    workspace_path: Path,
    *,
    timeout_seconds: float,
    poll_interval_seconds: float = 0.05,
    nonce: str | None = None,
) -> str:
    """Wait for the IDE extension to flush dirty editor buffers to disk."""

    if timeout_seconds <= 0 or timeout_seconds > 30:
        raise AppIdeFilesystemError("IDE save acknowledgement timeout must be in (0, 30]s")
    request_nonce = nonce or secrets.token_urlsafe(24)
    directory_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    try:
        session_descriptor = os.open(workspace_path.parent, directory_flags)
    except OSError as exc:
        raise AppIdeFilesystemError("IDE session directory is unavailable") from exc
    try:
        try:
            os.mkdir("runtime", mode=0o700, dir_fd=session_descriptor)
        except FileExistsError:
            pass
        try:
            runtime_descriptor = os.open("runtime", directory_flags, dir_fd=session_descriptor)
        except OSError as exc:
            raise AppIdeFilesystemError(
                "IDE runtime handoff path must be a regular directory"
            ) from exc
        try:
            try:
                os.unlink("save-ack.json", dir_fd=runtime_descriptor)
            except FileNotFoundError:
                pass
            _atomic_json_write_at(
                runtime_descriptor,
                "save-request.json",
                {
                    "schema": SAVE_REQUEST_SCHEMA,
                    "nonce": request_nonce,
                    "requested_at": datetime.now(timezone.utc).isoformat(),
                },
            )
            deadline = time.monotonic() + timeout_seconds
            while time.monotonic() < deadline:
                payload = _read_ack_at(runtime_descriptor)
                if payload is None:
                    time.sleep(poll_interval_seconds)
                    continue
                if payload.get("schema") != SAVE_ACK_SCHEMA:
                    raise AppIdeFilesystemError(
                        "IDE save acknowledgement has an unsupported schema"
                    )
                if payload.get("nonce") != request_nonce:
                    time.sleep(poll_interval_seconds)
                    continue
                if payload.get("ok") is not True:
                    message = payload.get("error")
                    detail = (
                        str(message) if isinstance(message, str) and message else "saveAll failed"
                    )
                    raise AppIdeFilesystemError(f"IDE did not flush editor buffers: {detail}")
                return request_nonce
        finally:
            os.close(runtime_descriptor)
    finally:
        os.close(session_descriptor)
    raise AppIdeFlushTimeout("Timed out waiting for the IDE to flush editor buffers")


def runtime_is_ready(workspace_path: Path, *, session_id: uuid.UUID) -> bool:
    """Fail closed unless the runtime published a safe marker for this generation."""

    directory_flags = os.O_RDONLY | os.O_DIRECTORY | getattr(os, "O_NOFOLLOW", 0)
    file_flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    descriptors: list[int] = []
    try:
        session_descriptor = os.open(workspace_path.parent, directory_flags)
        descriptors.append(session_descriptor)
        runtime_descriptor = os.open("runtime", directory_flags, dir_fd=session_descriptor)
        descriptors.append(runtime_descriptor)
        marker_descriptor = os.open("ready.json", file_flags, dir_fd=runtime_descriptor)
        descriptors.append(marker_descriptor)
        metadata = os.fstat(marker_descriptor)
        if not stat.S_ISREG(metadata.st_mode) or metadata.st_nlink != 1 or metadata.st_size > 4096:
            return False
        payload = os.read(marker_descriptor, 4097)
        if len(payload) > 4096:
            return False
        decoded = json.loads(payload.decode("utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return False
    finally:
        for descriptor in reversed(descriptors):
            os.close(descriptor)
    return bool(
        isinstance(decoded, dict)
        and decoded.get("schema") == READY_SCHEMA
        and decoded.get("session_id") == str(session_id)
        and decoded.get("ready") is True
    )


def _read_ack_at(directory_descriptor: int) -> dict[str, object] | None:
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
    try:
        descriptor = os.open("save-ack.json", flags, dir_fd=directory_descriptor)
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise AppIdeFilesystemError("IDE save acknowledgement is unreadable") from exc
    try:
        metadata = os.fstat(descriptor)
        if (
            not stat.S_ISREG(metadata.st_mode)
            or metadata.st_nlink != 1
            or metadata.st_size > 16_384
        ):
            raise AppIdeFilesystemError("IDE save acknowledgement is not a safe regular file")
        payload = bytearray()
        while chunk := os.read(descriptor, 16_385 - len(payload)):
            payload.extend(chunk)
            if len(payload) > 16_384:
                raise AppIdeFilesystemError("IDE save acknowledgement is too large")
    finally:
        os.close(descriptor)
    try:
        decoded = json.loads(bytes(payload).decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise AppIdeFilesystemError("IDE save acknowledgement is unreadable") from exc
    if not isinstance(decoded, dict):
        raise AppIdeFilesystemError("IDE save acknowledgement must be a JSON object")
    return decoded


def _atomic_json_write_at(
    directory_descriptor: int,
    filename: str,
    payload: dict[str, object],
) -> None:
    temporary = f".{filename}.{uuid.uuid4().hex}.tmp"
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0)
    descriptor = os.open(temporary, flags, 0o600, dir_fd=directory_descriptor)
    try:
        encoded = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
        view = memoryview(encoded)
        while view:
            written = os.write(descriptor, view)
            view = view[written:]
        os.fsync(descriptor)
        os.replace(
            temporary,
            filename,
            src_dir_fd=directory_descriptor,
            dst_dir_fd=directory_descriptor,
        )
    finally:
        os.close(descriptor)
        try:
            os.unlink(temporary, dir_fd=directory_descriptor)
        except FileNotFoundError:
            pass


__all__ = [
    "AppIdeFilesystemError",
    "AppIdeFlushTimeout",
    "READY_SCHEMA",
    "SAVE_ACK_SCHEMA",
    "SAVE_REQUEST_SCHEMA",
    "request_editor_flush",
    "runtime_is_ready",
]
