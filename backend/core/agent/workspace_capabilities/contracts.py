"""Workspace capability contracts."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from typing import Callable, Optional

# Callable that materializes a fresh blank workspace of this kind for a
# given project + owner and returns the new workspace_id. Powers the
# agent's ``open_workspace_tab`` tool when called without an explicit
# ``workspace_id`` ("make me a fresh spreadsheet"). Capabilities that
# don't expose a default-create path (e.g. transforms that always need
# an output binding) leave this as ``None``; the tool returns 400.
WorkspaceFactory = Callable[..., uuid.UUID]

# One-line summary of a workspace snapshot for the [Open workspace
# tabs] prompt block. Each capability owns the shape of its own
# snapshot; this collapses it to ~10-30 tokens for the agent to scan
# inactive tabs without paying the full state cost.
SnapshotSummarizer = Callable[[dict], str]


@dataclass(frozen=True)
class TabSummary:
    """One open tab as the agent sees it in the [Open workspace tabs] block.

    Lives in this module (rather than ``backend/api/research/router.py`` where
    it's populated) so ``backend/core/agent/prompts.py`` can import it
    without crossing the api → core layer. ``summary`` is the per-kind
    one-liner from ``WorkspaceCapability.summarize`` already applied.
    """

    tab_id: uuid.UUID
    position: int
    workspace_kind: str
    workspace_id: uuid.UUID
    is_active: bool
    summary: str


@dataclass(frozen=True)
class WorkspaceCapability:
    workspace_type: str
    workspace_kind: str
    label: str
    query_tool_names: tuple[str, ...]
    control_tool_names: tuple[str, ...]
    context_keys: tuple[str, ...]
    query_guidance: str
    control_guidance: str
    command_shape: str | None
    completion_guidance: str
    cautions: tuple[str, ...]
    test_marker: str
    # Optional. ``create_default_workspace(session, project_id,
    # user_id, label)`` returns the id of a freshly-created blank
    # workspace of this kind. Used by ``open_workspace_tab`` when the
    # agent calls it without an existing workspace_id. ``None`` means
    # the kind doesn't support agent-driven creation; the tool will
    # 400 with "this kind requires an existing workspace_id."
    create_default_workspace: Optional[WorkspaceFactory] = field(
        default=None, repr=False, compare=False
    )
    # Optional. ``summarize(state)`` returns a one-line summary of a
    # snapshot's ``state`` dict. Falls back to "no state yet" if not
    # registered or if the state doesn't match the kind's expected
    # shape — never raises.
    summarize: Optional[SnapshotSummarizer] = field(default=None, repr=False, compare=False)

    def validate(self) -> None:
        missing: list[str] = []
        for field_name in (
            "workspace_type",
            "workspace_kind",
            "label",
            "query_guidance",
            "test_marker",
        ):
            if not getattr(self, field_name):
                missing.append(field_name)
        if not self.query_tool_names and not self.control_tool_names:
            missing.append("query_tool_names/control_tool_names")
        if self.control_tool_names and not self.control_guidance:
            missing.append("control_guidance")
        if self.control_tool_names and not self.command_shape:
            missing.append("command_shape")
        if missing:
            raise RuntimeError(
                f"WorkspaceCapability {self.workspace_type!r} is incomplete: " + ", ".join(missing)
            )


__all__ = ["SnapshotSummarizer", "TabSummary", "WorkspaceCapability", "WorkspaceFactory"]
