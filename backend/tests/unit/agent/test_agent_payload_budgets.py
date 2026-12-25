"""Agent-facing payloads must fit the budget that shortens them.

`build_tool_history_content` bounds every tool result by the tool's own
``history_token_budget``, or the standard budget when it declares none, and
drops whole collection items past it before the model sees them. Two real
defects came from this: the connector catalog hid ~27 of 35 types (so the agent
reported a registered HTTP connector as missing), and the automation builder
contract -- the agent's own authoring rulebook -- was delivered inside a ~23K
composite result, of which it received about 8%.

These tests put every static agent-facing payload through that function with its
real tool, so the next one is caught here rather than in production behavior.
"""

from __future__ import annotations

import json

import pytest

import backend.core.connectors.sources  # noqa: F401 - registers connector types
from backend.core.agent.contracts import Tool
from backend.core.agent.loop.messages import build_tool_history_content
from backend.core.agent.workflow_automation.connectors import (
    load_available_connector_types,
)
from backend.core.agent.workflow_automation.contract import (
    automation_builder_contract_prompt,
)
from backend.core.agent.workflow_automation.tool_query import QueryWorkflowAutomationTool
from backend.core.agent.workspace_build.tool import BuildWorkspaceAssetTool

pytestmark = pytest.mark.unit


def _model_receives(tool_class: type[Tool], result: dict) -> str:
    """The text the model is given for ``result``, bounded as the loop bounds it."""
    tool = tool_class.__new__(tool_class)  # no DB needed
    content, _ = build_tool_history_content(
        result,
        json.dumps(result),
        is_error=False,
        llm_override=None,
        tool_name=tool.name(),
        paged=tool.paged_collections(),
        tool_budget_tokens=tool.history_token_budget(),
    )
    return content


def _query_workflow_automation_result() -> dict:
    """The shape query_workflow_automation returns, with catalogs populated."""
    return {
        "render_hint": "workflow_automation_list",
        "available_connectors": [],
        "available_connector_types": load_available_connector_types(),
        "available_operations": [],
        "context_assets": [],
        "workflows": [],
    }


def test_query_workflow_automation_result_fits_the_budget() -> None:
    result = _query_workflow_automation_result()
    received = _model_receives(QueryWorkflowAutomationTool, result)
    assert received == json.dumps(result), (
        f"{len(json.dumps(result))} chars were cut to {len(received)}; keep bulky reference "
        "material in the system prompt or behind an explicit per-item lookup"
    )


def test_connector_catalog_entries_all_survive_in_that_result() -> None:
    received = _model_receives(QueryWorkflowAutomationTool, _query_workflow_automation_result())
    for entry in load_available_connector_types():
        assert f'"{entry["connector_type"]}"' in received, entry["connector_type"]


def test_builder_contract_is_not_shipped_inside_tool_results() -> None:
    # It is requested explicitly through the workspace capability lookup,
    # whose complete large result is persisted for shell inspection.
    blob = json.dumps(_query_workflow_automation_result())
    assert "automation_contract" not in blob


def test_builder_contract_prompt_carries_the_real_rules() -> None:
    prompt = automation_builder_contract_prompt()
    # The rules that were being truncated away in the tool-result delivery.
    assert "http_dataset" in prompt
    assert "operational rule" in prompt.casefold()
    assert "never report a registered" in prompt.casefold()


def test_list_capabilities_result_fits_the_budget_and_details_on_request() -> None:
    tool = BuildWorkspaceAssetTool.__new__(BuildWorkspaceAssetTool)  # no DB needed

    compact = tool._list_capabilities(None)
    assert _model_receives(BuildWorkspaceAssetTool, compact) == json.dumps(compact)
    assert "detail_hint" in compact
    assert all(
        "control_guidance" not in capability
        for capability in compact["capabilities"]
        if "workspace_kind" in capability
    )

    # Detail for a workspace fits the budget and carries the real guidance.
    for kind in ("ontology", "network", "workflow_automation"):
        detailed = tool._list_capabilities({"workspace_kind": kind})
        match = [c for c in detailed["capabilities"] if c.get("workspace_kind") == kind]
        assert match and "control_guidance" in match[0], kind
        assert len(detailed["capabilities"]) == 1, kind
        assert _model_receives(BuildWorkspaceAssetTool, detailed) == json.dumps(detailed), kind

    assert "error" in tool._list_capabilities({"workspace_kind": "operations"})
