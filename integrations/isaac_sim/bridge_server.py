#!/usr/bin/env python3
"""Authenticated bounded process bridge between Lodge and NVIDIA Isaac Sim."""

from __future__ import annotations

import hmac
import json
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from http import HTTPStatus
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, unquote, urlparse

try:
    from .bridge_process import enforce_process_deadline, stop_process_group
    from .bridge_protocol import (
        PROTOCOL_VERSION,
        apply_event,
        executable_path,  # noqa: F401 - compatibility export
        validate_bind_host,  # noqa: F401 - compatibility export
        validate_request,
    )
    from .task_input_artifacts import InputArtifactConflict, TaskInputArtifactStore
    from .task_output_artifacts import TaskOutputArtifactStore, stream_output_response
except ImportError:
    from bridge_process import enforce_process_deadline, stop_process_group
    from bridge_protocol import (
        PROTOCOL_VERSION,
        apply_event,
        executable_path,  # noqa: F401 - compatibility export
        validate_bind_host,  # noqa: F401 - compatibility export
        validate_request,
    )
    from task_input_artifacts import InputArtifactConflict, TaskInputArtifactStore
    from task_output_artifacts import TaskOutputArtifactStore, stream_output_response

MAX_REQUEST_BYTES = 64 * 1024
MAX_EVENT_LINE_BYTES = 256 * 1024
MAX_OBSERVATIONS_PER_RESPONSE = 500
MAX_OBSERVATIONS_PER_TASK = 100_000
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled"}


@dataclass
class Task:
    task_id: str
    request: dict[str, Any]
    directory: Path
    process: subprocess.Popen[bytes] | None = None
    status: str = "queued"
    stage: str | None = None
    detail: str | None = None
    result: dict[str, Any] = field(default_factory=dict)
    error: str | None = None
    observations: list[dict[str, Any]] = field(default_factory=list)
    event_offset: int = 0
    command: tuple[str, ...] = ()
    started_at: float | None = None
    startup_attempts: int = 0

    @property
    def events_path(self) -> Path:
        return self.directory / "events.jsonl"


class TaskStore:
    def __init__(
        self,
        *,
        state_dir: Path,
        isaac_python: Path,
        runners: dict[str, Path],
        max_input_bytes: int = 512 * 1024 * 1024,
        max_output_bytes: int = 512 * 1024 * 1024,
        startup_timeout_seconds: float = 90.0,
        startup_retry_limit: int = 1,
        execution_timeout_seconds: float = 1_800.0,
    ):
        if not runners:
            raise ValueError("Isaac bridge requires at least one scene/task runner")
        self.state_dir = state_dir
        self.isaac_python = isaac_python
        self.runners = dict(runners)
        if startup_timeout_seconds <= 0 or startup_retry_limit < 0:
            raise ValueError("Isaac startup retry settings must be non-negative")
        if execution_timeout_seconds <= 0:
            raise ValueError("Isaac execution timeout must be positive")
        self.startup_timeout_seconds = startup_timeout_seconds
        self.startup_retry_limit = startup_retry_limit
        self.execution_timeout_seconds = execution_timeout_seconds
        self.input_artifacts = TaskInputArtifactStore(
            state_dir=self.state_dir,
            max_task_bytes=max_input_bytes,
        )
        self.output_artifacts = TaskOutputArtifactStore(
            state_dir=self.state_dir,
            max_task_bytes=max_output_bytes,
        )
        self.state_dir.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._tasks: dict[str, Task] = {}
        self._load_existing()

    def submit(self, request: dict[str, Any]) -> Task:
        validate_request(request)
        task_type = str(request["task_type"])
        runner = self.runners.get(task_type)
        if runner is None:
            raise ValueError(f"unsupported external task type: {task_type}")
        task_id = str(request["operation_run_id"])
        with self._lock:
            existing = self._tasks.get(task_id)
            if existing is not None:
                if existing.request != request:
                    raise ConflictError("operation_run_id was reused with a different request")
                return self.refresh(existing)
            active = [task for task in self._tasks.values() if task.status not in TERMINAL_STATUSES]
            if active:
                raise ConflictError(f"Isaac bridge is already executing task {active[0].task_id}")
            self.input_artifacts.validate_request(
                task_id=task_id,
                declared=request.get("input_artifacts"),
            )
            directory = self.state_dir / task_id
            directory.mkdir(mode=0o700, exist_ok=True)
            if (directory / "request.json").exists() or (directory / "status.json").exists():
                raise ConflictError(
                    f"Isaac task state for {task_id} exists but could not be recovered"
                )
            request_path = directory / "request.json"
            request_path.write_text(json.dumps(request, separators=(",", ":")), encoding="utf-8")
            events_path = directory / "events.jsonl"
            events_path.touch(mode=0o600)
            task = Task(task_id=task_id, request=request, directory=directory, status="running")
            task.command = (
                str(self.isaac_python),
                str(runner),
                "--request",
                str(request_path),
                "--events",
                str(events_path),
                "--headless",
            )
            self._tasks[task_id] = task
            self._launch(task)
            self._persist(task)
            return task

    def _launch(self, task: Task) -> None:
        task.startup_attempts += 1
        task.started_at = time.monotonic()
        task.stage = "starting"
        task.detail = f"Starting Isaac executor (attempt {task.startup_attempts})"
        stdout = (task.directory / "stdout.log").open("ab", buffering=0)
        stderr = (task.directory / "stderr.log").open("ab", buffering=0)
        launcher = Path(__file__).with_name("process_launcher.py")
        try:
            task.process = subprocess.Popen(
                (sys.executable, str(launcher), str(task.directory), *task.command),
                stdin=subprocess.DEVNULL,
                stdout=stdout,
                stderr=stderr,
            )
        except OSError as exc:
            task.status = "failed"
            task.error = f"could not launch Isaac executor: {exc}"
        finally:
            stdout.close()
            stderr.close()

    def stage_input(
        self,
        *,
        task_id: str,
        name: str,
        source: Any,
        size_bytes: int,
        sha256: str,
        content_type: str,
    ) -> dict[str, Any]:
        with self._lock:
            return self.input_artifacts.stage(
                task_id=task_id,
                name=name,
                source=source,
                size_bytes=size_bytes,
                sha256=sha256,
                content_type=content_type,
            )

    def get(self, task_id: str) -> Task:
        with self._lock:
            task = self._tasks.get(task_id)
            if task is None:
                raise KeyError(task_id)
            return self.refresh(task)

    def cancel(self, task_id: str) -> Task:
        with self._lock:
            task = self.get(task_id)
            if task.status in TERMINAL_STATUSES:
                return task
            process = task.process
            if process is not None and process.poll() is None:
                stop_process_group(process)
            task.status = "cancelled"
            task.stage = "cancelled"
            task.detail = "Task cancelled by Lodge"
            self._persist(task)
            return task

    def refresh(self, task: Task) -> Task:
        self._read_events(task)
        self._retry_stalled_startup(task)
        if task.status not in TERMINAL_STATUSES and enforce_process_deadline(
            task.process,
            started_at=task.started_at,
            timeout_seconds=self.execution_timeout_seconds,
        ):
            task.status = "failed"
            task.stage = "failed"
            task.error = "Isaac executor exceeded its configured execution timeout"
        process = task.process
        if process is not None:
            exit_code = process.poll()
            if exit_code is not None and exit_code != 0 and task.status not in TERMINAL_STATUSES:
                task.status = "failed"
                task.error = f"Isaac executor exited with status {exit_code}"
            elif exit_code is not None and task.status not in TERMINAL_STATUSES:
                task.status = "failed"
                task.error = f"Isaac executor exited with status {exit_code} without a result"
        self._persist(task)
        return task

    def _retry_stalled_startup(self, task: Task) -> None:
        process = task.process
        if (
            process is None
            or process.poll() is not None
            or (task.event_offset and task.stage not in {"initializing", "loading"})
            or task.started_at is None
            or time.monotonic() - task.started_at < self.startup_timeout_seconds
        ):
            return
        retry_available = task.startup_attempts <= self.startup_retry_limit
        if not retry_available:
            stop_process_group(process)
            task.status = "failed"
            task.stage = "failed"
            task.error = (
                f"Isaac executor produced no startup event after {task.startup_attempts} attempt(s)"
            )
            return
        stop_process_group(process)
        task.events_path.write_bytes(b"")
        self._launch(task)

    def response(self, task: Task, *, after: int) -> dict[str, Any]:
        task = self.refresh(task)
        process_active = task.process is not None and task.process.poll() is None
        if task.status == "succeeded" and not process_active:
            try:
                task.result["output_artifacts"] = self.output_artifacts.validate_result(
                    task_id=task.task_id,
                    result=task.result,
                )
            except ValueError as exc:
                task.status = "failed"
                task.stage = "failed"
                task.error = str(exc)
                self._persist(task)
        finalizing = task.status == "succeeded" and process_active
        if after < 0 or after > len(task.observations):
            raise ValueError("invalid observation cursor")
        observations = task.observations[after : after + MAX_OBSERVATIONS_PER_RESPONSE]
        cursor = after + len(observations)
        return {
            "protocol_version": PROTOCOL_VERSION,
            "task_id": task.task_id,
            "status": "running" if finalizing else task.status,
            "cursor": cursor,
            "has_more": cursor < len(task.observations),
            "stage": "finalizing" if finalizing else task.stage,
            "detail": "Waiting for executor exit" if finalizing else task.detail,
            "observations": observations,
            "result": task.result,
            "error": task.error,
        }

    def _read_events(self, task: Task) -> None:
        with task.events_path.open("rb") as source:
            source.seek(task.event_offset)
            while line := source.readline(MAX_EVENT_LINE_BYTES + 1):
                if len(line) > MAX_EVENT_LINE_BYTES:
                    task.status = "failed"
                    task.error = "Isaac executor emitted an oversized event"
                    break
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    break
                apply_event(task, event, max_observations=MAX_OBSERVATIONS_PER_TASK)
                task.event_offset = source.tell()
                if task.status == "failed" and task.error:
                    break

    def _persist(self, task: Task) -> None:
        payload = {
            "task_id": task.task_id,
            "status": task.status,
            "stage": task.stage,
            "detail": task.detail,
            "result": task.result,
            "error": task.error,
            "event_offset": task.event_offset,
        }
        temporary = task.directory / "status.json.tmp"
        temporary.write_text(json.dumps(payload, separators=(",", ":")), encoding="utf-8")
        temporary.replace(task.directory / "status.json")

    def _load_existing(self) -> None:
        for directory in sorted(self.state_dir.iterdir()):
            request_path = directory / "request.json"
            status_path = directory / "status.json"
            events_path = directory / "events.jsonl"
            if not directory.is_dir() or not all(
                path.is_file() for path in (request_path, status_path, events_path)
            ):
                continue
            try:
                request = json.loads(request_path.read_text(encoding="utf-8"))
                saved = json.loads(status_path.read_text(encoding="utf-8"))
                task = Task(
                    task_id=str(saved["task_id"]),
                    request=request,
                    directory=directory,
                    status=str(saved["status"]),
                    stage=saved.get("stage"),
                    detail=saved.get("detail"),
                    result=dict(saved.get("result") or {}),
                    error=saved.get("error"),
                )
                self._read_events(task)
                if task.status not in TERMINAL_STATUSES:
                    task.status = "failed"
                    task.error = "Isaac bridge restarted while the executor was running"
                self._tasks[task.task_id] = task
                self._persist(task)
            except (KeyError, OSError, TypeError, ValueError, json.JSONDecodeError) as exc:
                print(f"Ignoring invalid Isaac bridge state in {directory}: {exc}", file=sys.stderr)


class ConflictError(ValueError):
    pass


class BridgeHandler(BaseHTTPRequestHandler):
    server: BridgeHTTPServer

    def do_GET(self) -> None:  # noqa: N802 - stdlib HTTP handler API
        parsed = urlparse(self.path)
        if parsed.path == "/v1/health":
            self._json(HTTPStatus.OK, {"status": "ok", "protocol_version": PROTOCOL_VERSION})
            return
        if not self._authorized():
            return
        parts = parsed.path.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["v1", "task-outputs"]:
            stream_output_response(
                self,
                self.server.store,
                task_id=unquote(parts[2]),
                name=unquote(parts[3]),
            )
            return
        if len(parts) == 3 and parts[:2] == ["v1", "tasks"]:
            try:
                after = int(parse_qs(parsed.query).get("after", ["0"])[0])
                task = self.server.store.get(parts[2])
                self._json(HTTPStatus.OK, self.server.store.response(task, after=after))
            except KeyError:
                self._json(HTTPStatus.NOT_FOUND, {"error": "task not found"})
            except ValueError as exc:
                self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def do_PUT(self) -> None:  # noqa: N802 - stdlib HTTP handler API
        if not self._authorized():
            return
        parts = urlparse(self.path).path.strip("/").split("/")
        if len(parts) != 4 or parts[:2] != ["v1", "task-inputs"]:
            self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})
            return
        try:
            size_bytes = int(self.headers.get("Content-Length", "0"))
            task_id = unquote(parts[2])
            name = unquote(parts[3])
            metadata = self.server.store.stage_input(
                task_id=task_id,
                name=name,
                source=self.rfile,
                size_bytes=size_bytes,
                sha256=self.headers.get("X-Lodge-Content-SHA256", ""),
                content_type=self.headers.get("Content-Type", "application/octet-stream"),
            )
            self._json(
                HTTPStatus.OK,
                {
                    "protocol_version": PROTOCOL_VERSION,
                    "task_id": task_id,
                    "name": metadata["name"],
                    "size_bytes": metadata["size_bytes"],
                    "sha256": metadata["sha256"],
                },
            )
        except InputArtifactConflict as exc:
            self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
        except ValueError as exc:
            self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})

    def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler API
        if not self._authorized():
            return
        parsed = urlparse(self.path)
        if parsed.path == "/v1/tasks":
            try:
                request = self._request_json()
                task = self.server.store.submit(request)
                self._json(HTTPStatus.ACCEPTED, self.server.store.response(task, after=0))
            except ConflictError as exc:
                self._json(HTTPStatus.CONFLICT, {"error": str(exc)})
            except ValueError as exc:
                self._json(HTTPStatus.UNPROCESSABLE_ENTITY, {"error": str(exc)})
            return
        parts = parsed.path.strip("/").split("/")
        if len(parts) == 4 and parts[:2] == ["v1", "tasks"] and parts[3] == "cancel":
            try:
                task = self.server.store.cancel(parts[2])
                self._json(HTTPStatus.OK, self.server.store.response(task, after=0))
            except KeyError:
                self._json(HTTPStatus.NOT_FOUND, {"error": "task not found"})
            return
        self._json(HTTPStatus.NOT_FOUND, {"error": "not found"})

    def log_message(self, format: str, *args: object) -> None:
        print(f"{self.address_string()} {format % args}", flush=True)

    def _authorized(self) -> bool:
        supplied = self.headers.get("Authorization", "")
        expected = f"Bearer {self.server.token}"
        if not hmac.compare_digest(supplied, expected):
            self._json(HTTPStatus.UNAUTHORIZED, {"error": "unauthorized"})
            return False
        return True

    def _request_json(self) -> dict[str, Any]:
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError as exc:
            raise ValueError("invalid Content-Length") from exc
        if not 0 < length <= MAX_REQUEST_BYTES:
            raise ValueError("request body must be between 1 byte and 64 KiB")
        try:
            payload = json.loads(self.rfile.read(length))
        except json.JSONDecodeError as exc:
            raise ValueError("request body must be valid JSON") from exc
        if not isinstance(payload, dict):
            raise ValueError("request body must be a JSON object")
        return payload

    def _json(self, status: HTTPStatus, payload: dict[str, Any]) -> None:
        body = json.dumps(payload, separators=(",", ":")).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


class BridgeHTTPServer(ThreadingHTTPServer):
    def __init__(self, address: tuple[str, int], *, store: TaskStore, token: str):
        super().__init__(address, BridgeHandler)
        self.store = store
        self.token = token


if __name__ == "__main__":
    try:
        from .bridge_cli import main
    except ImportError:
        from bridge_cli import main

    main(task_store_type=TaskStore, server_type=BridgeHTTPServer)
