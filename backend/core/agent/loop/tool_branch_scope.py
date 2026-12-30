"""Authoritative project-branch scope for agent tool calls."""

from __future__ import annotations

import uuid
from contextlib import contextmanager
from dataclasses import dataclass
from typing import Any, Iterator

from backend.core.ontology.branch_scope import (
    current_project_branch_id,
    selected_branch_scope,
)


@dataclass
class ToolBranchScope:
    """Keep a mid-turn branch checkout stable across later tool calls."""

    branch_id: uuid.UUID | None

    @classmethod
    def from_current(cls) -> ToolBranchScope:
        return cls(branch_id=current_project_branch_id())

    @contextmanager
    def enter(self) -> Iterator[None]:
        with selected_branch_scope(self.branch_id):
            yield

    @staticmethod
    def is_checkout(tool_name: str, tool_input: dict[str, Any]) -> bool:
        return tool_name == "control_project_branch" and tool_input.get("action") in {
            "create",
            "switch_to_main",
        }

    def observe_result(self, tool_name: str, result: Any) -> None:
        """Adopt a branch checked out directly or through the shell SDK."""

        if tool_name not in {"control_project_branch", "execute_shell"} or not isinstance(
            result, dict
        ):
            return
        if result.get("checked_out") is not True:
            return
        branch = result.get("branch")
        if not isinstance(branch, dict):
            return
        raw_id = branch.get("id")
        if raw_id is None and branch.get("is_main") is True:
            self.branch_id = None
            return
        try:
            self.branch_id = uuid.UUID(str(raw_id))
        except (TypeError, ValueError):
            return


__all__ = ["ToolBranchScope"]
