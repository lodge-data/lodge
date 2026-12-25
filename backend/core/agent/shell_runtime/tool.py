"""Single model-facing tool for the sandboxed Lodge workbench runtime."""

from __future__ import annotations

import asyncio
import contextlib
import shlex
import threading
import uuid
from pathlib import Path
from typing import Any, Callable, Iterable

from backend.core.agent.contracts import AgentInvocationContext, Tool
from backend.core.agent.loop.model_payload import APPROX_BYTES_PER_TOKEN
from backend.core.agent.permissions import SESSION, ToolPreview
from backend.core.agent.run_python.inspect_source import RENDERABLE_SUFFIXES
from backend.core.agent.shell_runtime.broker import CapabilityBroker, capability_socket_path
from backend.core.agent.shell_runtime.deadline import ApprovalAwareDeadline
from backend.core.agent.shell_runtime.limits import STDERR_PREVIEW_CHARS, STDOUT_PREVIEW_CHARS
from backend.core.agent.shell_runtime.session import (
    MAX_APPROVAL_WAIT_SECONDS,
    WALL_CLOCK_SECONDS,
    execute_command,
    shell_workdir,
)
from backend.core.ontology.branch_scope import current_project_branch_id, pin_project_branch
from backend.core.project_branches.namespace import current_project_branch_namespace


def staged_inputs_note(staged_inputs: list[dict[str, Any]]) -> str | None:
    """Point at the vision read path when a staged attachment is renderable.

    Discoverability guidance, not behavior: the hint rides on the staging
    event itself — the one moment the agent provably has a file in hand it
    may need to LOOK at. The full teaching lives in the execute_shell
    description; this carries only the ready-to-paste command. Filenames
    are user-controlled, so the command is escaped at both layers
    (json.dumps for the JSON argument, shlex.quote for the shell word).
    """
    renderable = [
        path
        for entry in staged_inputs
        if (path := str(entry.get("path") or ""))
        and Path(path).suffix.lower() in RENDERABLE_SUFFIXES
    ]
    if not renderable:
        return None
    source = (
        "from lodge_agent import run_python; "
        f"run_python(action='inspect_file', path={renderable[0]!r})"
    )
    return (
        f"{renderable[0]} is renderable: `python -c {shlex.quote(source)}` "
        "returns its pages to you as images."
    )


# The previews as serialized JSON (escaped quotes, newlines, and non-ASCII
# characters grow them by up to half again for typical output), plus notes,
# the result-file listing, and staged-input entries.
SHELL_RESULT_HISTORY_TOKENS = (
    (STDOUT_PREVIEW_CHARS + STDERR_PREVIEW_CHARS) * 3 // 2 + 6_000
) // APPROX_BYTES_PER_TOKEN


class AgentShellTool(Tool):
    def __init__(
        self,
        *,
        conversation_id: uuid.UUID,
        capabilities: Iterable[Tool],
        input_stager: Callable[[Path], list[dict[str, Any]]] | None = None,
        authorize: Callable[[], bool] | None = None,
    ) -> None:
        self._conversation_id = conversation_id
        self._capabilities = tuple(capabilities)
        self._input_stager = input_stager
        self._authorize = authorize

    def name(self) -> str:
        return "execute_shell"

    @property
    def capability_names(self) -> tuple[str, ...]:
        return tuple(tool.name() for tool in self._capabilities)

    def schema(self) -> dict[str, Any]:
        return {
            "name": self.name(),
            "description": (
                "Run a shell command in the persistent project workbench. Use normal "
                "files, scripts, Python, and Unix tools. Reuse known SDK contracts; search "
                "unfamiliar capabilities with `lodge tools <query>`. Inspect `lodge help <name>` "
                "or exact arguments with `lodge help <name> --fields <field> ...`, then import the "
                "capability directly from `lodge_agent` and call it with keyword arguments. "
                "For complex CLI inputs, write JSON to a persistent workbench file and use "
                "`lodge call <name> --file <path>`; do not hand-escape nested JSON in Bash. "
                "The complete generated catalog is `.lodge/capabilities.json`. Files and "
                "`/tmp` persist across calls for this conversation, including after "
                "switching project branches. "
                "Chat attachments are staged as real files under inputs/. To SEE one "
                "(an image, PDF, or Office file) instead of only parsing its bytes, "
                'call `python -c "from lodge_agent import run_python; '
                "run_python(action='inspect_file', path='inputs/<file>')\"` — the "
                "rendered pages come back to you as images. Shell-side OCR or pixel "
                "parsing is never needed. "
                "Use run_python(action='install_packages', requirements=[...]) to add "
                "Python packages; start a new shell command after installation. "
                "Commands have no direct network or credentials; Lodge calls cross a "
                "scoped broker and mutations retain operator approval. Output is never "
                "discarded: the first 20,000 characters of stdout and the last 4,000 of "
                "stderr come back inline, and a longer stream returns a note naming its "
                "complete file and how to read the rest. Every SDK call's complete JSON "
                "result is saved, and `capability_results` lists each call's file path."
            ),
            "parameters": {
                "type": "object",
                "properties": {
                    "command": {"type": "string", "minLength": 1, "maxLength": 200_000},
                    "timeout_seconds": {
                        "type": "integer",
                        "minimum": 1,
                        "maximum": WALL_CLOCK_SECONDS,
                        "default": WALL_CLOCK_SECONDS,
                        "description": (
                            "Shell execution deadline, excluding time waiting for operator "
                            "approval. Total approval wait is bounded separately."
                        ),
                    },
                },
                "required": ["command"],
                "additionalProperties": False,
            },
        }

    def search_hint(self) -> str | None:
        return "use a sandboxed shell and the Lodge SDK for any project task"

    def history_token_budget(self) -> int | None:
        # Room for the full stdout and stderr previews plus the result-file
        # listing; the default budget would cut the previews back to ~4k
        # characters of mid-JSON text, the very truncation the previews avoid.
        return SHELL_RESULT_HISTORY_TOKENS

    def mutation_kind(self, tool_input: dict[str, Any]) -> str:
        return SESSION

    def preview(self, tool_input: dict[str, Any]) -> ToolPreview | None:
        return None

    async def execute(self, tool_input: dict[str, Any]) -> dict[str, Any]:
        if self._authorize is not None and not self._authorize():
            return {"error": "Permission denied for shell execution."}
        command = str(tool_input.get("command") or "").strip()
        if not command:
            return {"error": "command is required"}
        timeout = int(tool_input.get("timeout_seconds") or WALL_CLOCK_SECONDS)
        timeout = max(1, min(timeout, WALL_CLOCK_SECONDS))
        branch_namespace = current_project_branch_namespace()
        staged_inputs = (
            await asyncio.to_thread(
                self._input_stager,
                shell_workdir(self._conversation_id, branch_namespace),
            )
            if self._input_stager is not None
            else []
        )
        context = self._invocation_context or AgentInvocationContext(
            conversation_id=self._conversation_id,
            model_id=None,
            tool_name=self.name(),
            tool_call_id=None,
            turn_index=None,
        )
        socket_path = capability_socket_path()
        deadline = ApprovalAwareDeadline(timeout, MAX_APPROVAL_WAIT_SECONDS)
        cancel_event = threading.Event()
        broker = CapabilityBroker(
            socket_path=socket_path,
            tools=self._capabilities,
            context=context,
            call_timeout_seconds=timeout,
            deadline=deadline,
            cancel_event=cancel_event,
        )
        async with broker:
            execution = asyncio.create_task(
                asyncio.to_thread(
                    execute_command,
                    conversation_id=self._conversation_id,
                    branch_namespace=branch_namespace,
                    command=command,
                    schemas=broker.schemas,
                    socket_path=socket_path,
                    timeout_seconds=timeout,
                    cancel_event=cancel_event,
                    deadline=deadline,
                )
            )
            try:
                result = await asyncio.shield(execution)
            except asyncio.CancelledError:
                cancel_event.set()
                with contextlib.suppress(Exception):
                    await asyncio.shield(execution)
                raise
        if self._authorize is not None and not self._authorize():
            return {"error": "The command's saved inputs are no longer available to this person."}
        if staged_inputs:
            result["staged_inputs"] = staged_inputs
            note = staged_inputs_note(staged_inputs)
            if note is not None:
                result["staged_inputs_note"] = note
        if broker.vision_images:
            result["_vision_images"] = broker.vision_images
            if broker.vision_caption:
                result["_vision_caption"] = broker.vision_caption
        if broker.branch_id != current_project_branch_id():
            pin_project_branch(broker.branch_id)
        if broker.checkout_result is not None:
            for key in ("checked_out", "project_id", "conversation_id", "branch"):
                if key in broker.checkout_result:
                    result[key] = broker.checkout_result[key]
        return result


__all__ = ["AgentShellTool", "staged_inputs_note"]
