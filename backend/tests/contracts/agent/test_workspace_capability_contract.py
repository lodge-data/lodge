from __future__ import annotations

import re
from pathlib import Path

from backend.core.agent.app_workspace.sdk_reference import app_sdk_reference
from backend.core.agent.contracts import Tool
from backend.core.agent.prompts import build_system_prompt
from backend.core.agent.workflow_automation.contract import automation_builder_contract
from backend.core.agent.workspace_capabilities import (
    all_workspace_capabilities,
    validate_workspace_capabilities,
    workspace_context_key_names,
    workspace_types,
)


class _PromptTool(Tool):
    def __init__(self, name: str) -> None:
        self._name = name

    def name(self) -> str:
        return self._name

    def schema(self) -> dict:
        return {
            "name": self._name,
            "description": "Capability-specific contract.",
            "parameters": {"type": "object", "properties": {}},
        }

    async def execute(self, tool_input: dict) -> dict:
        return {}


def test_app_sdk_agent_reference_matches_the_runtime_boundary() -> None:
    repo_root = Path(__file__).resolve().parents[4]
    module_source = (repo_root / "frontend/src/modules/app-workspace/appSdkModule.ts").read_text()
    operations_source = (repo_root / "sdks/typescript/src/operations.ts").read_text()
    reference = app_sdk_reference()

    # The sandbox module re-exports the shared SDK namespaces by destructuring
    # (`export const { a, b } = operations;`) and defines host-only functions
    # directly (`export const refreshData = ...`), or re-exports named methods
    # from an SDK module. Every documented method must
    # be one of those, or the agent is told about a function apps cannot call.
    exported = {
        name.strip()
        for block in (
            re.findall(r"export const \{([^}]+)\} =", module_source)
            + re.findall(r"export\s*\{([^}]+)\}\s*from", module_source)
        )
        for name in block.split(",")
        if name.strip()
    } | set(re.findall(r"export const ([A-Za-z][A-Za-z0-9]*)\s*=", module_source))
    exported.update(
        item.strip().split(" as ")[-1]
        for block in re.findall(r"export \{([^}]+)\} from [\"'][^\"']+[\"']", module_source)
        for item in block.split(",")
        if item.strip()
    )
    for method in reference["methods"]:
        assert method["name"] in exported, method["name"]
    assert '"targetEntityId"' in operations_source
    assert 'o.targetEntityId, "targetEntityId"' in operations_source


def test_registry_contract() -> None:
    validate_workspace_capabilities()
    caps = {cap.workspace_type: cap for cap in all_workspace_capabilities()}
    assert set(caps) == {
        "network",
        "document_workspace",
        "transform",
        "spreadsheet",
        "ontology",
        "workflow_automation",
        "app",
        "model_studio",
        "video",
    }
    assert "transform" in workspace_types()
    for cap in caps.values():
        assert cap.workspace_kind
        assert cap.label
        assert cap.context_keys
        assert cap.query_guidance
        assert cap.test_marker
        if cap.control_tool_names:
            assert cap.control_guidance
            assert cap.command_shape

    context_keys = workspace_context_key_names()
    assert "transform_id" in context_keys
    assert "version" in context_keys
    assert "active_tab" in context_keys


def test_automation_contract_remains_discoverable_from_capability_output() -> None:
    contract = automation_builder_contract()
    interface = contract["function_interface"]
    assert interface["entrypoint"] == "def run(context): ..."
    assert any("inputs is a list" in item for item in interface["context_contract"])
    assert "recurring_ingestion_boundary" in contract["authoring_posture"]
    assert "source registry" in contract["authoring_posture"]["recurring_ingestion_boundary"]


def test_system_prompt_is_stable_and_ignores_ephemeral_project_state() -> None:
    manifest = [
        _PromptTool("execute_shell"),
        _PromptTool("get_project_overview"),
        _PromptTool("tool_search"),
    ]
    baseline = build_system_prompt("One", manifest)
    contextual = build_system_prompt(
        "Secret project name",
        [*manifest, _PromptTool("control_transform_workspace")],
        data_sources=[{"name": "private data", "doc_count": 99}],
        workspace_context={
            "workspace_kind": "transform",
            "transform_id": "00000000-0000-4000-8000-000000000123",
        },
        tab_summaries=[],
        supports_vision_images=True,
        project_branch={"name": "feature/ambient-branch"},
    )

    assert contextual == baseline
    assert "You are a Lodge agent" in baseline
    assert "generated Lodge SDK" in baseline
    assert "lodge tools" in baseline
    # The runtime names the typed read tools and tool_search the manifest
    # holds; other tools and the open workspace never reach the prompt.
    assert "get_project_overview" in baseline
    assert "tool_search" in baseline
    assert "control_transform_workspace" not in baseline
    assert "00000000-0000-4000-8000-000000000123" not in baseline
    assert "private data" not in baseline
    assert "feature/ambient-branch" not in baseline
