"""Project-scoped capability broker for the sandbox SDK."""

from __future__ import annotations

import asyncio
import concurrent.futures
import contextvars
import json
import os
import re
import socket
import threading
import uuid
from contextlib import nullcontext
from pathlib import Path
from typing import Any, Iterable

from backend.core.agent import approvals, permissions
from backend.core.agent.background_work import note_changed_ids
from backend.core.agent.capability_catalog import CapabilityCatalog
from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.loop.vision import (
    MAX_VISION_IMAGES,
    VISION_CAPTION_KEY,
    VISION_IMAGE_KEY,
    extract_vision_images,
)
from backend.core.agent.provenance import provenance_emitted
from backend.core.agent.shell_runtime.deadline import ApprovalAwareDeadline
from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    selected_branch_scope,
)
from backend.core.sandbox.egress_broker import default_socket_path

_MAX_REQUEST_BYTES = 8 * 1024 * 1024
_MAX_SEARCH_QUERY_CHARS = 500
_MAX_RESPONSE_BYTES = 128 * 1024 * 1024


class CapabilityBroker:
    def __init__(
        self,
        *,
        socket_path: Path,
        tools: Iterable[Tool],
        context: AgentInvocationContext,
        call_timeout_seconds: float | None = None,
        deadline: ApprovalAwareDeadline | None = None,
        cancel_event: threading.Event | None = None,
    ) -> None:
        self.socket_path = socket_path
        self._call_timeout_seconds = call_timeout_seconds
        self._deadline = deadline
        self._cancel_event = cancel_event
        self._catalog = CapabilityCatalog(tool for tool in tools if tool.name() != "execute_shell")
        self._context = context
        self._server: socket.socket | None = None
        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._approved_subjects: set[tuple[str, str]] = set()
        self._branch_id = current_project_branch_id()
        self._checkout_result: dict[str, Any] | None = None
        self._vision_images: list[str] = []
        self._vision_caption: str | None = None
        self._owner_loop = _running_loop_or_none()
        self._inflight: concurrent.futures.Future[Any] | None = None

    @property
    def branch_id(self) -> uuid.UUID | None:
        """Branch selected by the latest capability call in this broker."""

        return self._branch_id

    @property
    def checkout_result(self) -> dict[str, Any] | None:
        return self._checkout_result

    @property
    def vision_images(self) -> list[str]:
        return self._vision_images[:MAX_VISION_IMAGES]

    @property
    def vision_caption(self) -> str | None:
        return self._vision_caption

    @property
    def schemas(self) -> list[dict]:
        return self._catalog.schemas

    def __enter__(self) -> "CapabilityBroker":
        self.socket_path.unlink(missing_ok=True)
        server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        server.bind(str(self.socket_path))
        # Group access: a package-backed shell job runs bwrap with --cap-drop
        # ALL, so its jailed root reaches this socket only through the jobs
        # gid it shares with the API, exactly as for the egress broker.
        os.chmod(self.socket_path, 0o660)  # nosec B103 - jobs group only; no world access
        server.listen(8)
        server.settimeout(0.5)
        self._server = server
        call_context = contextvars.copy_context()
        self._thread = threading.Thread(
            target=lambda: call_context.run(self._serve),
            daemon=True,
        )
        self._thread.start()
        return self

    def __exit__(self, *_exc: object) -> None:
        self._shutdown()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self.socket_path.unlink(missing_ok=True)

    async def __aenter__(self) -> "CapabilityBroker":
        return self.__enter__()

    async def __aexit__(self, *_exc: object) -> None:
        """Close from the owner loop without blocking it.

        The broker thread may be waiting on a capability that runs on this very
        loop; joining it synchronously here would stall the loop (and that
        capability) for the whole join timeout.
        """
        self._shutdown()
        if self._thread is not None:
            await asyncio.to_thread(self._thread.join, 5)
        self.socket_path.unlink(missing_ok=True)

    def _shutdown(self) -> None:
        """Stop serving and cancel a capability still running for a gone shell."""
        self._stop.set()
        if self._server is not None:
            self._server.close()
        inflight = self._inflight
        if inflight is not None:
            inflight.cancel()

    def _serve(self) -> None:
        while not self._stop.is_set():
            try:
                connection, _ = self._server.accept()  # type: ignore[union-attr]
            except socket.timeout:
                continue
            except OSError:
                return
            with connection:
                try:
                    request = self._read(connection)
                    response = {"ok": True, "result": self._dispatch(request)}
                except Exception as exc:  # noqa: BLE001 - RPC errors are serialized
                    response = {"ok": False, "error": str(exc)}
                self._write(connection, response)

    def _dispatch(self, request: dict[str, Any]) -> Any:
        action = str(request.get("action") or "")
        if action == "capabilities":
            return self._catalog.summaries()
        if action == "search":
            return self._search(request)
        name = str(request.get("name") or "")
        try:
            tool = self._catalog.resolve(name)
        except KeyError:
            raise ValueError(f"unknown Lodge capability: {name!r}")
        if action == "describe":
            return self._catalog.describe(name)
        if action != "call":
            raise ValueError(f"unknown broker action: {action!r}")
        arguments = request.get("arguments") or {}
        if not isinstance(arguments, dict):
            raise ValueError("capability arguments must be an object")
        with selected_branch_scope(self._branch_id):
            self._authorize(tool, arguments)
            nested_call_id = _nested_tool_call_id(self._context.tool_call_id, name)
            tool.set_invocation_context(
                AgentInvocationContext(
                    conversation_id=self._context.conversation_id,
                    model_id=self._context.model_id,
                    tool_name=name,
                    tool_call_id=nested_call_id,
                    turn_index=self._context.turn_index,
                    user_id=self._context.user_id,
                    run_id=self._context.run_id,
                    permission_mode=self._context.permission_mode,
                    mutation_recorder=self._context.mutation_recorder,
                    nested_tool_event_sink=self._context.nested_tool_event_sink,
                )
            )
            result, branch_id = self._run_capability(tool, arguments)
            if tool.mutation_kind(arguments) not in permissions.UNGATED:
                note_changed_ids(result)
        if (
            name == "control_app_workspace"
            and arguments.get("action") == "run_preview"
            and isinstance(result, dict)
            and not result.get("error")
            and result.get("action") == "run_preview"
            and result.get("render_hint") == "app_workspace_command"
            and isinstance(result.get("command"), dict)
            and result["command"].get("action") == "run_preview"
            and provenance_emitted(result)
            and self._context.nested_tool_event_sink is not None
        ):
            self._context.nested_tool_event_sink(
                name,
                nested_call_id,
                {
                    "action": "run_preview",
                    "render_hint": "app_workspace_command",
                    "command": result["command"],
                },
            )
        result = self._relay_vision_result(result)
        self._branch_id = branch_id
        if name == "control_project_branch" and isinstance(result, dict):
            if result.get("checked_out") is True:
                self._checkout_result = result
        return result

    def _search(self, request: dict[str, Any]) -> dict[str, Any]:
        """Rank capabilities with the same index ``tool_search`` uses.

        A query that matches no term still returns its nearest suggestions,
        labeled ``relevant: false``, so the CLI never answers with nothing.
        """

        query = str(request.get("query") or "").strip()
        if not query:
            raise ValueError("search query must not be empty")
        if len(query) > _MAX_SEARCH_QUERY_CHARS:
            raise ValueError(f"search query exceeds {_MAX_SEARCH_QUERY_CHARS} characters")
        offset = request.get("offset", 0)
        limit = request.get("limit")
        if not isinstance(offset, int) or offset < 0:
            raise ValueError("search offset must be a nonnegative integer")
        if limit is not None and (not isinstance(limit, int) or limit < 1):
            raise ValueError("search limit must be a positive integer")
        names, relevant = self._catalog.search(query)
        window = names[offset : None if limit is None else offset + limit]
        return {
            "matches": [self._catalog.summary(name) for name in window],
            "total": len(names),
            "offset": offset,
            "relevant": relevant,
        }

    def _run_capability(
        self, tool: Tool, arguments: dict[str, Any]
    ) -> tuple[Any, uuid.UUID | None]:
        """Execute a capability on the event loop that owns its clients.

        Capabilities hold loop-bound async clients (the pgvector pool, the
        embedding HTTP client) created on the agent's own loop. Running a call
        on a fresh ``asyncio.run`` loop in this broker thread touched those
        clients from a foreign loop and failed with "attached to a different
        event loop". The owning loop is idle while the shell runs (it awaits
        the shell in a worker thread), so the call is submitted back to it.
        ``run_coroutine_threadsafe`` copies this thread's context, so the
        branch scope selected above applies to the call.
        """

        coroutine = _execute_with_branch(tool, arguments)
        loop = self._owner_loop
        if loop is None or not loop.is_running():
            # A broker opened outside any event loop has no loop-bound owner.
            return asyncio.run(coroutine)
        future = asyncio.run_coroutine_threadsafe(coroutine, loop)
        self._inflight = future
        if self._stop.is_set():
            # Closed between submission and registration; nobody will read it.
            future.cancel()
        try:
            return future.result(timeout=self._call_timeout_seconds)
        except concurrent.futures.TimeoutError:
            future.cancel()
            raise TimeoutError(
                f"{tool.name()} exceeded the {self._call_timeout_seconds}s shell deadline"
            ) from None
        finally:
            self._inflight = None

    def _relay_vision_result(self, result: Any) -> Any:
        images = extract_vision_images(result)
        if not images or not isinstance(result, dict):
            return result
        remaining = MAX_VISION_IMAGES - len(self._vision_images)
        if remaining > 0:
            self._vision_images.extend(images[:remaining])
        caption = result.get(VISION_CAPTION_KEY)
        if isinstance(caption, str) and caption.strip():
            self._vision_caption = caption.strip()
        bounded = dict(result)
        bounded.pop(VISION_IMAGE_KEY, None)
        bounded["vision_images_relayed"] = len(images)
        return bounded

    def _authorize(self, tool: Tool, arguments: dict[str, Any]) -> None:
        if self._ended():
            raise TimeoutError("shell is no longer running")
        mutation_kind = tool.mutation_kind(arguments)
        preview = tool.preview(arguments)
        subject = preview.subject if preview is not None else ""
        resolution = permissions.resolve(
            mode=permissions.PermissionMode.parse(self._context.permission_mode),
            mutation_kind=mutation_kind,
            preview=preview,
            already_approved=(mutation_kind, subject) in self._approved_subjects,
        )
        if resolution.outcome is permissions.Outcome.ALLOW:
            self._record(tool, mutation_kind)
            return
        if resolution.outcome is permissions.Outcome.BLOCK:
            raise PermissionError(resolution.reason or "capability call was blocked")
        conversation_id = self._context.conversation_id
        if conversation_id is None or preview is None:
            raise PermissionError("capability mutation requires an attached operator")
        request = approvals.create_request(
            conversation_id,
            kind=mutation_kind,
            subject=preview.subject,
            reason=preview.summary,
            tool=tool.name(),
            details=[{"label": key, "value": value} for key, value in preview.details],
            reversible=preview.reversible,
        )
        wait = self._deadline.waiting_for_approval() if self._deadline else nullcontext()
        with wait:
            outcome = approvals.wait_for_decision_blocking(request, cancel_requested=self._ended)
        if self._ended():
            raise TimeoutError("shell is no longer running")
        if not outcome.approved:
            raise PermissionError(f"operator did not approve {tool.name()} ({outcome.decision})")
        if outcome.remember:
            self._approved_subjects.add((mutation_kind, subject))
        self._record(tool, mutation_kind)

    def _ended(self) -> bool:
        return (
            self._stop.is_set()
            or (self._cancel_event is not None and self._cancel_event.is_set())
            or (self._deadline is not None and self._deadline.expired())
        )

    def _record(self, tool: Tool, mutation_kind: str) -> None:
        """Write-ahead record of an allowed capability call, as the loop does."""
        try:
            permissions.record_allowed_mutation(
                self._context.mutation_recorder,
                tool_name=tool.name(),
                mutation_kind=mutation_kind,
            )
        except permissions.MutationNotRecorded as exc:
            raise PermissionError(str(exc)) from exc

    @staticmethod
    def _read(connection: socket.socket) -> dict[str, Any]:
        size = int.from_bytes(_recv_exact(connection, 8), "big")
        if size <= 0 or size > _MAX_REQUEST_BYTES:
            raise ValueError("invalid capability request size")
        payload = json.loads(_recv_exact(connection, size).decode("utf-8"))
        if not isinstance(payload, dict):
            raise ValueError("capability request must be an object")
        return payload

    @staticmethod
    def _write(connection: socket.socket, payload: dict[str, Any]) -> None:
        encoded = json.dumps(payload, default=str).encode("utf-8")
        if len(encoded) > _MAX_RESPONSE_BYTES:
            encoded = json.dumps(
                {"ok": False, "error": "capability response exceeded 128 MiB"}
            ).encode("utf-8")
        try:
            connection.sendall(len(encoded).to_bytes(8, "big") + encoded)
        except (BrokenPipeError, ConnectionResetError):
            # The shell process may be cancelled while a capability is finishing.
            # Its response no longer has a consumer, so the broker can drop it.
            return


def _recv_exact(connection: socket.socket, size: int) -> bytes:
    chunks: list[bytes] = []
    remaining = size
    while remaining:
        chunk = connection.recv(min(65536, remaining))
        if not chunk:
            raise OSError("capability socket closed while reading")
        chunks.append(chunk)
        remaining -= len(chunk)
    return b"".join(chunks)


def _running_loop_or_none() -> asyncio.AbstractEventLoop | None:
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def capability_socket_path() -> Path:
    return default_socket_path()


async def _execute_with_branch(
    tool: Tool, arguments: dict[str, Any]
) -> tuple[Any, uuid.UUID | None]:
    result = await tool.execute(arguments)
    return result, current_project_branch_id()


def _nested_tool_call_id(parent: str | None, name: str) -> str:
    base = re.sub(r"[^A-Za-z0-9_-]+", "-", parent or "shell").strip("-") or "shell"
    capability = re.sub(r"[^A-Za-z0-9_-]+", "-", name).strip("-") or "capability"
    return f"{base[:48]}-{capability[:48]}-{uuid.uuid4().hex[:12]}"


__all__ = ["CapabilityBroker", "capability_socket_path"]
