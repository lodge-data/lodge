"""The agent's authoring guidance names what the runtime actually allows.

A clean SIOP walkthrough run stalled because the guidance left working features
undiscoverable (effect bindings that read the target's live value, actions
backed by a function that computes at execution), and because app code called an
agent-only tool through ``call()``. These tests tie the guidance to the code.
"""

from __future__ import annotations

import pytest

from backend.api.ontology.operations_schemas import EFFECT_SCHEMA_DESCRIPTION
from backend.core.agent.app_workspace.sdk_reference import app_sdk_reference
from backend.core.agent.ontology_workspace.runtime_control_fields import RUNTIME_CONTROL_FIELDS
from backend.modules.app_workspaces.capability_call_findings import capability_call_findings
from backend.modules.app_workspaces.capability_names import APP_WORKSPACE_CAPABILITY_NAMES
from backend.modules.app_workspaces.static_analysis import analyze_sources
from backend.modules.ontology.operations.effect_shapes import RUN_SELECTOR_KEYS


@pytest.mark.parametrize(
    "description",
    [RUNTIME_CONTROL_FIELDS["effect_schema"]["description"], EFFECT_SCHEMA_DESCRIPTION],
    ids=["agent", "api"],
)
def test_effect_guidance_documents_every_run_selector(description: str) -> None:
    undocumented = sorted(key for key in RUN_SELECTOR_KEYS if f"{{'{key}'" not in description)
    assert not undocumented, f"effect guidance omits bindings: {undocumented}"


def test_function_adapter_guidance_names_its_config_keys() -> None:
    config = RUNTIME_CONTROL_FIELDS["adapter_config"]["description"]
    for key in ("function_id", "output_parameters", "operation_parameters", "graph_snapshot"):
        assert key in config, key


def test_sdk_call_note_names_every_app_callable_capability() -> None:
    note = next(m["note"] for m in app_sdk_reference()["methods"] if m["name"] == "call")
    assert all(name in note for name in APP_WORKSPACE_CAPABILITY_NAMES)


def test_calling_an_agent_only_capability_is_a_source_finding() -> None:
    sources = {
        "src/App.tsx": (
            "import { call } from '@lodge/sdk';\n"
            "const rows = await call('query_project_sql', { sql: 'select 1' });\n"
            'const graph = await sdk.call("query_ontology", {});\n'
        ),
        "src/styles.css": "call('query_project_sql')",
    }
    findings = capability_call_findings(sources)
    assert [(f.kind, f.path) for f in findings] == [("unavailable_app_capability", "src/App.tsx")]
    assert "query_project_sql" in findings[0].message
    assert any(f.kind == "unavailable_app_capability" for f in analyze_sources(sources, {}))


def test_allowlisted_and_dynamic_calls_are_not_flagged() -> None:
    sources = {
        "src/a.ts": "".join(f"call('{name}', {{}});\n" for name in APP_WORKSPACE_CAPABILITY_NAMES)
        + "call(capabilityName, {});\n"
    }
    assert capability_call_findings(sources) == []
