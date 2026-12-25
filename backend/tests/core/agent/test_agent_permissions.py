"""Permission modes, previews, and the registration ratchet.

The rail is only real if nothing can opt out of it, so the registry
tests matter as much as the resolution tests: a mutating tool that
forgets to describe itself must fail at startup, not write silently in
production.
"""

import pytest

from backend.core.agent.contracts import Tool
from backend.core.agent.permissions import (
    READ,
    Outcome,
    PermissionMode,
    ToolPreview,
    resolve,
)
from backend.core.agent.registry import ToolRegistry


class _ReadTool(Tool):
    def name(self) -> str:
        return "read_thing"

    def schema(self) -> dict:
        return {
            "name": "read_thing",
            "description": "Read a thing.",
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict):
        return {}

    def is_read_only(self) -> bool:
        return True


class _WriteTool(Tool):
    """A well-behaved mutating tool: classified and previewable."""

    def name(self) -> str:
        return "write_thing"

    def schema(self) -> dict:
        return {
            "name": "write_thing",
            "description": "Write a thing.",
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict):
        return {}

    def mutation_kind(self, tool_input: dict) -> str:
        return "thing_write"

    def preview(self, tool_input: dict) -> ToolPreview:
        return ToolPreview(
            summary="Rename automation 'nightly-sync' to 'hourly-sync'",
            subject="automation:nightly-sync",
            details=[("node_keys", "fetch, transform"), ("schedule", "0 * * * *")],
        )


class _UnclassifiedWriteTool(_WriteTool):
    def name(self) -> str:
        return "sloppy_write"

    def schema(self) -> dict:
        return {**super().schema(), "name": "sloppy_write"}

    mutation_kind = Tool.mutation_kind  # type: ignore[assignment]


class _UnpreviewableWriteTool(_WriteTool):
    def name(self) -> str:
        return "invisible_write"

    def schema(self) -> dict:
        return {**super().schema(), "name": "invisible_write"}

    preview = Tool.preview  # type: ignore[assignment]


# --- the ratchet ------------------------------------------------------


def test_read_tool_registers_without_a_preview() -> None:
    ToolRegistry().register_core(_ReadTool())


def test_well_behaved_write_tool_registers() -> None:
    ToolRegistry().register_core(_WriteTool())


def test_unclassified_write_tool_is_refused() -> None:
    with pytest.raises(ValueError, match="mutation_kind"):
        ToolRegistry().register_core(_UnclassifiedWriteTool())


def test_unpreviewable_write_tool_is_refused() -> None:
    with pytest.raises(ValueError, match="preview"):
        ToolRegistry().register_core(_UnpreviewableWriteTool())


# --- previews ---------------------------------------------------------


def test_preview_rejects_an_empty_summary() -> None:
    with pytest.raises(ValueError):
        ToolPreview(summary="   ", subject="automation:x")


def test_preview_rejects_a_missing_subject() -> None:
    with pytest.raises(ValueError):
        ToolPreview(summary="Do a thing", subject="")


def test_preview_event_carries_the_specifics() -> None:
    event = _WriteTool().preview({}).to_event()
    assert event["subject"] == "automation:nightly-sync"
    assert {"label": "schedule", "value": "0 * * * *"} in event["details"]


# --- mode resolution --------------------------------------------------


@pytest.mark.parametrize("mode", list(PermissionMode))
def test_reads_are_never_gated(mode: PermissionMode) -> None:
    assert resolve(mode=mode, mutation_kind=READ, preview=None).outcome is Outcome.ALLOW


def test_approve_mode_prompts_on_a_write() -> None:
    preview = _WriteTool().preview({})
    result = resolve(
        mode=PermissionMode.APPROVE, mutation_kind="thing_write", preview=preview
    )
    assert result.outcome is Outcome.PROMPT
    assert result.preview is preview


def test_auto_mode_applies_without_prompting() -> None:
    result = resolve(
        mode=PermissionMode.AUTO,
        mutation_kind="thing_write",
        preview=_WriteTool().preview({}),
    )
    assert result.outcome is Outcome.ALLOW


def test_plan_mode_blocks_writes_with_an_actionable_reason() -> None:
    result = resolve(
        mode=PermissionMode.PLAN,
        mutation_kind="thing_write",
        preview=_WriteTool().preview({}),
    )
    assert result.outcome is Outcome.BLOCK
    assert "plan mode" in (result.reason or "")


def test_prior_run_approval_stops_re_prompting() -> None:
    result = resolve(
        mode=PermissionMode.APPROVE,
        mutation_kind="thing_write",
        preview=_WriteTool().preview({}),
        already_approved=True,
    )
    assert result.outcome is Outcome.ALLOW


def test_write_without_a_preview_is_blocked_not_allowed() -> None:
    # Belt and braces behind the registry ratchet: if an unpreviewable
    # write ever reaches resolution, refusing beats approving blind.
    result = resolve(
        mode=PermissionMode.APPROVE, mutation_kind="thing_write", preview=None
    )
    assert result.outcome is Outcome.BLOCK


# --- mode parsing -----------------------------------------------------


def test_unknown_mode_defaults_to_approve() -> None:
    # An unrecognised stored value must never widen what the agent may do.
    assert PermissionMode.parse("yolo") is PermissionMode.APPROVE
    assert PermissionMode.parse(None) is PermissionMode.APPROVE
    assert PermissionMode.parse("") is PermissionMode.APPROVE


def test_known_modes_round_trip() -> None:
    assert PermissionMode.parse("auto") is PermissionMode.AUTO
    assert PermissionMode.parse("PermissionMode.AUTO") is PermissionMode.AUTO
    assert PermissionMode.parse(" PLAN ") is PermissionMode.PLAN
    assert PermissionMode.parse(PermissionMode.APPROVE) is PermissionMode.APPROVE
