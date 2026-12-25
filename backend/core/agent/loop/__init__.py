"""Core agent loop package facade."""

from typing import Any

__all__ = ["AgentLoop"]


def __getattr__(name: str) -> Any:
    if name == "AgentLoop":
        from backend.core.agent.loop.runner import AgentLoop

        return AgentLoop
    raise AttributeError(name)
