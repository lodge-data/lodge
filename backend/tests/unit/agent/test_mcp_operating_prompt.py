"""External agents get the same app patch formats and conventions as Lodge's own agent."""

from __future__ import annotations

from backend.api.mcp import prompts
from backend.core.agent.app_workspace.patch_reference import (
    PATCH_FORMATS,
    SOURCE_CONVENTIONS,
)


def test_the_operating_prompt_file_carries_the_patch_formats_verbatim() -> None:
    text = prompts._PROMPT_FILE.read_text(encoding="utf-8")
    assert PATCH_FORMATS.strip() in text


def test_get_lodge_instructions_serves_the_patch_formats_and_the_source_conventions() -> None:
    prompts.operating_instructions.cache_clear()
    served = prompts.instructions_tool_result()["content"][0]["text"]
    assert PATCH_FORMATS.strip() in served
    assert SOURCE_CONVENTIONS.strip() in served
    assert "/api/ontology/entities/profiles/batch" in served
    assert "observation_id" in served
