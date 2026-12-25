"""Source-aware resolution policy must reach the instructions agents actually receive."""

from __future__ import annotations

import asyncio

import pytest

from backend.api.mcp import prompts as mcp_prompts
from backend.core.agent.prompts import build_system_prompt
from backend.core.agent.skills.tool import LoadSkillTool


class _Tool:
    def __init__(self, name: str) -> None:
        self._name = name

    def name(self) -> str:
        return self._name


def _served_mcp_instructions() -> str:
    mcp_prompts.operating_instructions.cache_clear()
    result = mcp_prompts.instructions_tool_result()
    assert result["isError"] is False
    return result["content"][0]["text"]


def _instructions(channel: str) -> str:
    if channel == "mcp":
        return _served_mcp_instructions()
    tools = [_Tool("execute_shell")] if channel == "shell" else [_Tool("tool_search")]
    return build_system_prompt("Source policy test", tools)


def test_served_mcp_setup_workflow_reports_real_progress_and_verifies_refresh() -> None:
    instructions = " ".join(_served_mcp_instructions().split())
    for requirement in (
        "continue the whole requested workflow",
        "continue independent work",
        "A queued run has not completed",
        "use the authorized recovery path",
        "Do not imply background continuation or live updates",
        "verify the saved schedule and a real refresh",
        "the requested result, its data, and its refresh have been checked",
    ):
        assert requirement in instructions


@pytest.fixture(params=["shell", "direct", "mcp"])
def instructions(request) -> str:
    return " ".join(_instructions(request.param).split())


def test_served_instructions_require_source_contract_reuse(instructions: str) -> None:
    for requirement in (
        "Before writing world entities from a new or changed source",
        "source asset IDs",
        "existing scoped resolution contracts",
        "contract ID and version",
        "Reuse applicable saved policy",
        "do not create a parallel contract or type just because a source is new",
        "explain when no identity resolution is required",
    ):
        assert requirement in instructions
    assert instructions.index("trusted namespaced identifiers") < instructions.index(
        "actual configured Fellegi-Sunter"
    )


def test_served_instructions_distinguish_scorers_and_gate_fallback(instructions: str) -> None:
    for requirement in (
        "representative calibration and authorized binary-semantics acknowledgement",
        "profile label alone does not enable that backend",
        "Never forge operator-only settings",
        "M2 retrieves candidate pairs through embeddings/ANN; it does not decide identity",
        "M3 scores categorical outcomes, including specialization and insufficient context",
        "Codex LLM judge for the uncertain tail only when the saved policy "
        "explicitly configures it",
        "cost/scale is authorized",
        "No silent LLM/provider fallback, deterministic downgrade or custom transform fallback",
        "hold or route to the configured review path",
    ):
        assert requirement in instructions


def test_served_instructions_bound_work_without_bypassing_saved_policy(instructions: str) -> None:
    for requirement in (
        "Normalization transforms may clean comparison values while preserving originals",
        "custom fuzzy matching, deduplication or identity merges must not bypass",
        "source record counts -> blocked candidate counts and coverage -> scoring frontier",
        "batches/checkpoints and estimated cost",
        "Do not guess an all-pairs workload",
        "Prepare current M2 embeddings when the selected contract uses ANN",
        "inspect backend/coverage/decisions before claiming success",
        "per-property survivorship and prior accept/reject decisions",
        "a match score alone must not choose surviving facts",
        "representative pairs with auto-merge disabled",
        "Retry/resume only as the recorded run state permits",
        "Choose within existing delegated policy",
        "ask only for genuinely missing identity semantics",
        "not ordinary implementation choices",
    ):
        assert requirement in instructions


def test_served_instructions_leave_cross_source_identity_to_reviewed_resolution(
    instructions: str,
) -> None:
    for requirement in (
        "Only resolution decides that records from different sources name the same thing",
        "no joins on names, first names, initials or nicknames, no hand-kept alias lists",
        "Carry each source's own label or account",
        "people accept or reject them in review, and those decisions carry forward",
        "Only identifiers the contract treats as hard",
    ):
        assert requirement in instructions


def test_mcp_and_both_lodge_runtimes_receive_identical_source_policy() -> None:
    def policy(text: str) -> str:
        start = text.index("# Source-aware identity resolution")
        end_marker = "not ordinary implementation choices."
        end = text.index(end_marker, start) + len(end_marker)
        return " ".join(text[start:end].split())

    served = [policy(_instructions(channel)) for channel in ("shell", "direct", "mcp")]
    assert served[0] == served[1] == served[2]


def test_skill_discovery_covers_source_ingestion_before_duplicates_exist() -> None:
    tool = LoadSkillTool()
    description = tool.schema()["description"]
    assert "source ingestion or refresh" in description
    assert "before materialization" in description
    assert "source-specific identity/matching policy" in description
    result = asyncio.run(tool.execute({"name": "resolution"}))
    assert result["skill"] == "resolution"
    assert "list_resolution_contracts" in result["router"]
    assert "contract ID/version" in result["router"]
    assert "tool_search" in result["required_tools_hint"]
    assert "control_ontology_workspace" in result["required_tools"]
    assert "query_ontology_workspace" in result["required_tools"]
    assert "await_background_work" in result["required_tools"]


def test_loaded_skill_requires_real_fs_and_reports_actual_lane_coverage() -> None:
    result = asyncio.run(LoadSkillTool().execute({"name": "resolution"}))
    router = " ".join(result["router"].split())
    for requirement in (
        "`binary_fs_scorer` configuration",
        "acknowledged_binary_entity_type",
        "Selecting a profile labelled Fellegi-Sunter alone does not activate",
        "The agent cannot author that or assert binary semantics",
        "M2 is the entity embedding encoder",
        "M3 is the contextual categorical scorer",
        "cannot express either specialization direction",
        "ready, approved model exposed by the project's resolution options",
        "source evidence",
        "cannot-link",
        "survivorship",
        "scoring_backend",
        "embedding_ann_blind_entities",
        "oversized_blocks",
        "embedding_frontier_k",
        "expensive adjudication-work dial",
        "cheap ANN reservoir",
        "it is not the M3 cost dial",
        "not proof that a requested FS/M3/LLM lane actually ran",
        "Never match identities across sources in a transform",
        "let the contract propose the candidates",
    ):
        assert requirement in router
