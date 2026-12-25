"""Function output provenance contract.

Agent-authored functions may materialize assets through managed
pipelines. Those output edges must remain agent-emitted and AI-marked so the
provenance profile cannot classify generated data as human-authored.
"""

from __future__ import annotations

import uuid
from typing import Any

import pytest

import backend.modules.managed_pipelines.runs.finalization as run_finalization
from backend.models.assets.edges import (
    EMITTER_KIND_AGENT,
    EMITTER_KIND_USER_DIRECT,
    EmitterEnvelope,
)
from backend.models.pipelines.runs import ManagedPipelineRun
from backend.modules.assets import AssetKind
from backend.modules.lineage.emitter_manifest import LINEAGE_EMITTER_MANIFEST
from backend.modules.locators_format import format_locator_breadcrumb
from backend.modules.locators_validation import LocatorValidationError, validate_asset_locator

pytestmark = pytest.mark.unit

_RUN_FINALIZATION_SITE_ID = (
    "backend/modules/managed_pipelines/runs/finalization.py"
    "::record_workflow_output_lineage_edge::record_edge:1"
)


def test_function_output_edges_use_agent_emitter_and_ai_provenance(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    tenant_id = uuid.uuid4()
    project_id = uuid.uuid4()
    definition_id = uuid.uuid4()
    run_id = uuid.uuid4()
    actor_id = uuid.uuid4()
    function_id = uuid.uuid4()
    run_node_id = uuid.uuid4()
    datatable_id = uuid.uuid4()
    captured: list[dict[str, Any]] = []

    def fake_record_edge(*_: Any, **kwargs: Any) -> None:
        captured.append(kwargs)

    monkeypatch.setattr(run_finalization, "record_edge", fake_record_edge)
    monkeypatch.setattr(run_finalization._step_lineage, "asset_in_run_project", lambda *_: True)
    run = ManagedPipelineRun(
        id=run_id,
        tenant_id=tenant_id,
        project_id=project_id,
        definition_id=definition_id,
        definition_version=1,
        run_key="contract:workflow-function-output",
        trigger_reason="manual",
        actor_id=actor_id,
    )

    run_finalization.record_workflow_output_lineage_edge(
        object(),  # type: ignore[arg-type]
        run,
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(datatable_id),
            "run_node_id": str(run_node_id),
            "node_key": "join_crypto_market_data",
            "role": "joined_crypto_market_data",
            "function_id": str(function_id),
            "function_name": "Join crypto market data",
            "function_emitter": {
                "kind": EMITTER_KIND_AGENT,
                "user_id": str(actor_id),
                "model_id": "codex-test",
                "conversation_id": str(uuid.uuid4()),
                "tool_name": "control_workflow_automation",
                "extra": {"tool_call_id": "call_test"},
            },
            "ai_provenance": {
                "origin_class": "downstream_ai",
                "mark_type": "asset",
                "traceability": "whole_asset",
                "action": "function_authoring",
            },
        },
    )

    assert len(captured) == 1
    edge = captured[0]
    assert edge["upstream_kind"] == AssetKind.WORKFLOW_AUTOMATION
    assert edge["upstream_id"] == definition_id
    assert edge["downstream_kind"] == AssetKind.DATATABLE
    assert edge["downstream_id"] == datatable_id
    assert edge["edge_type"] == "produces"
    assert edge["created_by"] == actor_id
    assert edge["tenant_id"] == tenant_id
    assert edge["locator"] == {
        "surface": "output",
        "run_id": str(run_id),
        "run_node_id": str(run_node_id),
        "node_key": "join_crypto_market_data",
        "output_role": "joined_crypto_market_data",
        "function_id": str(function_id),
    }
    assert edge["downstream_locator"] is None

    emitter = edge["emitter"]
    assert isinstance(emitter, EmitterEnvelope)
    assert emitter.emitter_kind == EMITTER_KIND_AGENT
    assert emitter.user_id == actor_id
    assert emitter.model_id == "codex-test"
    assert emitter.run_id == run_id
    assert emitter.tool_name == "control_workflow_automation"
    assert emitter.extra["tool_call_id"] == "call_test"
    assert emitter.extra["managed_pipeline_definition_id"] == str(definition_id)
    assert emitter.extra["managed_pipeline_run_id"] == str(run_id)
    assert emitter.extra["managed_pipeline_node_key"] == "join_crypto_market_data"

    metadata = edge["edge_metadata"]
    assert metadata["source"] == "workflow_automation_run"
    assert metadata["managed_pipeline_run_id"] == str(run_id)
    assert metadata["managed_pipeline_run_node_id"] == str(run_node_id)
    assert metadata["function_id"] == str(function_id)
    assert metadata["function_name"] == "Join crypto market data"
    assert metadata["ai_provenance"]["origin_class"] == "downstream_ai"
    assert metadata["ai_provenance"]["mark_type"] == "asset"
    assert metadata["ai_provenance"]["traceability"] == "whole_asset"
    assert metadata["ai_provenance"]["action"] == "function_run"


def test_function_output_edges_preserve_manual_function_emitter(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    actor_id = uuid.uuid4()
    captured: list[dict[str, Any]] = []

    def fake_record_edge(*_: Any, **kwargs: Any) -> None:
        captured.append(kwargs)

    monkeypatch.setattr(run_finalization, "record_edge", fake_record_edge)
    monkeypatch.setattr(run_finalization._step_lineage, "asset_in_run_project", lambda *_: True)
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        definition_version=1,
        run_key="contract:manual-workflow-function-output",
        trigger_reason="manual",
        actor_id=actor_id,
    )

    run_finalization.record_workflow_output_lineage_edge(
        object(),  # type: ignore[arg-type]
        run,
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(uuid.uuid4()),
            "function_id": str(uuid.uuid4()),
            "function_name": "Custom human reviewed function",
            "function_emitter": {
                "kind": EMITTER_KIND_USER_DIRECT,
                "user_id": str(actor_id),
                "tool_name": "function_editor",
            },
        },
    )

    assert len(captured) == 1
    emitter = captured[0]["emitter"]
    assert isinstance(emitter, EmitterEnvelope)
    assert emitter.emitter_kind == EMITTER_KIND_USER_DIRECT
    assert emitter.user_id == actor_id
    assert emitter.tool_name == "function_editor"
    assert "ai_provenance" not in captured[0]["edge_metadata"]


def test_function_output_lineage_skips_missing_output_asset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []

    def fake_record_edge(*_: Any, **kwargs: Any) -> None:
        captured.append(kwargs)

    monkeypatch.setattr(run_finalization, "record_edge", fake_record_edge)
    monkeypatch.setattr(run_finalization._step_lineage, "asset_in_run_project", lambda *_: False)
    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        definition_version=1,
        run_key="contract:missing-workflow-function-output",
        trigger_reason="manual",
        actor_id=uuid.uuid4(),
    )

    run_finalization.record_workflow_output_lineage_edge(
        object(),  # type: ignore[arg-type]
        run,
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(uuid.uuid4()),
            "function_id": str(uuid.uuid4()),
            "function_name": "Missing materialized output",
        },
    )

    assert captured == []


def test_function_output_lineage_skips_cross_project_output_asset(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    captured: list[dict[str, Any]] = []
    seen_run_project: list[uuid.UUID] = []

    def fake_record_edge(*_: Any, **kwargs: Any) -> None:
        captured.append(kwargs)

    def fake_belongs_to_project(
        _session: Any,
        _kind: AssetKind,
        _asset_id: uuid.UUID,
        run: ManagedPipelineRun,
    ) -> bool:
        seen_run_project.append(run.project_id)
        return False

    run = ManagedPipelineRun(
        id=uuid.uuid4(),
        tenant_id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        definition_id=uuid.uuid4(),
        definition_version=1,
        run_key="contract:cross-project-workflow-function-output",
        trigger_reason="manual",
        actor_id=uuid.uuid4(),
    )
    monkeypatch.setattr(run_finalization, "record_edge", fake_record_edge)
    monkeypatch.setattr(
        run_finalization._step_lineage,
        "asset_in_run_project",
        fake_belongs_to_project,
    )

    run_finalization.record_workflow_output_lineage_edge(
        object(),  # type: ignore[arg-type]
        run,
        {
            "asset_kind": AssetKind.DATATABLE.value,
            "asset_id": str(uuid.uuid4()),
            "function_id": str(uuid.uuid4()),
            "function_name": "Foreign output",
        },
    )

    assert seen_run_project == [run.project_id]
    assert captured == []


def test_function_output_emitter_manifest_names_agent_contract() -> None:
    entry = next(
        entry for entry in LINEAGE_EMITTER_MANIFEST if entry.site_id == _RUN_FINALIZATION_SITE_ID
    )

    assert entry.event_contract == "function outputs use agent emitter and ai provenance"
    assert "run node output locator" in entry.locator_contract


def test_workflow_automation_locator_contract_is_explicit_and_human_readable() -> None:
    run_id = uuid.uuid4()
    run_node_id = uuid.uuid4()
    function_id = uuid.uuid4()

    locator = validate_asset_locator(
        AssetKind.WORKFLOW_AUTOMATION,
        {
            "surface": "output",
            "node_key": "join_crypto_market_data",
            "node_type": "function_run",
            "run_id": str(run_id),
            "run_node_id": str(run_node_id),
            "output_role": "joined_crypto_market_data",
            "function_id": str(function_id),
            "config_path": "/nodes/join_crypto_market_data/settings",
        },
    )

    assert locator == {
        "surface": "output",
        "node_key": "join_crypto_market_data",
        "node_type": "function_run",
        "run_id": str(run_id),
        "run_node_id": str(run_node_id),
        "output_role": "joined_crypto_market_data",
        "function_id": str(function_id),
        "config_path": "/nodes/join_crypto_market_data/settings",
    }
    assert (
        format_locator_breadcrumb(AssetKind.WORKFLOW_AUTOMATION, locator)
        == "Pipeline > output > node join_crypto_market_data"
        f" > run {str(run_id)[:8]} > step {str(run_node_id)[:8]}"
        " > output joined_crypto_market_data"
        f" > function {str(function_id)[:8]}"
        " > config /nodes/join_crypto_market_data/settings"
    )

    with pytest.raises(LocatorValidationError):
        validate_asset_locator(
            AssetKind.WORKFLOW_AUTOMATION,
            {"surface": "output", "raw_json_blob": {"not": "allowed"}},
        )
