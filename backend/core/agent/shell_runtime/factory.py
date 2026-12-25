"""Construction for the model-facing shell and its shared governed inputs."""

from __future__ import annotations

import uuid
from collections.abc import Iterable

from backend.core.agent.contracts import Tool
from backend.core.agent.shell_runtime.tool import AgentShellTool


def build_agent_shell(
    *, conversation_id: uuid.UUID, capabilities: Iterable[Tool], input_stager=None, authorize=None
) -> AgentShellTool:
    available = tuple(capabilities)
    run_python = next(
        (tool for tool in available if tool.name() == "run_python"),
        None,
    )
    return AgentShellTool(
        conversation_id=conversation_id,
        capabilities=available,
        authorize=authorize,
        input_stager=(
            (lambda workdir: input_stager(workdir=workdir))
            if input_stager is not None
            else (getattr(run_python, "stage_conversation_inputs") if run_python else None)
        ),
    )


__all__ = ["build_agent_shell"]
