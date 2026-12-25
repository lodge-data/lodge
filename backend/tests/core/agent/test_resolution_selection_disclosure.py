"""Agent discovery must describe executable resolution policy, not profile marketing."""

from __future__ import annotations

import asyncio

import pytest

from backend.core.agent.ontology_workspace import OntologyWorkspaceControlTool
from backend.core.agent.ontology_workspace.resolution_contract_actions import (
    resolution_contract_payload,
)
from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.tests.core.agent.workspace_build_tool_test_helpers import auth_user

pytestmark = pytest.mark.unit


def contract(**overrides):
    return EntityResolutionContract(
        **{"entity_type_name": "person", "strategy": "probabilistic_auto", **overrides}
    )


def test_profile_alone_does_not_advertise_a_statistical_scorer():
    payload = resolution_contract_payload(
        contract(metadata_json={"resolution_profile": "structured_probabilistic"})
    )
    assert payload["resolution_profile"] == "structured_probabilistic"
    assert payload["scoring_method"] == "categorical"
    assert payload["statistical_scorer"] == {"enabled": False}
    assert "Fellegi" not in payload["matching_method"]
    assert payload["resolution_model"] is None


@pytest.mark.parametrize("profile", ["hybrid_semantic", "agentic_comprehensive"])
def test_semantic_profile_does_not_claim_a_pinned_model_or_codex_choice(profile):
    payload = resolution_contract_payload(contract(metadata_json={"resolution_profile": profile}))
    assert payload["scoring_method"] == "categorical"
    assert payload["resolution_model"] is None
    assert payload["categorical_scorer"] == "deployment_M3_or_configured_Codex"
    assert "even with review_mode=manual" in payload["unpinned_scorer_note"]


def test_enabled_binary_scorer_reports_its_comparisons_and_adjudicated_tail():
    # The retired undecided_pairs key no longer sends FS's tail to people.
    configured = {
        "enabled": True,
        "acknowledged_binary_entity_type": True,
        "comparisons": [{"field": "canonical_name", "required": True}],
        "undecided_pairs": "human_review",
    }
    payload = resolution_contract_payload(contract(metadata_json={"binary_fs_scorer": configured}))
    assert payload["scoring_method"] == "fellegi_sunter"
    assert payload["statistical_scorer"] == {"enabled": True, "configuration": configured}
    assert payload["categorical_scorer"] == "deployment_M3_or_configured_Codex"
    assert payload["matching_method"] == "Fellegi-Sunter followed by categorical adjudication"


def test_invalid_binary_configuration_is_reported_instead_of_claiming_it_runs():
    payload = resolution_contract_payload(
        contract(metadata_json={"binary_fs_scorer": {"enabled": True}})
    )
    assert payload["scoring_method"] == "invalid"
    assert "acknowledged_binary_entity_type" in payload["configuration_error"]


@pytest.mark.parametrize("strategy", ["disabled", "deterministic_only"])
def test_nonprobabilistic_strategy_does_not_advertise_stale_semantic_metadata(strategy):
    payload = resolution_contract_payload(
        contract(
            strategy=strategy,
            metadata_json={
                "resolution_profile": "hybrid_semantic",
                "resolution_scoring_method": "configured_model",
                "learned_scorer_model_asset_id": "unused-model",
            },
        )
    )
    assert payload["scoring_method"] == strategy
    assert payload["statistical_scorer"]["enabled"] is False
    assert payload["categorical_scorer"] == "none"
    assert payload["resolution_model"] is None


def test_configured_model_and_codex_tail_are_disclosed_as_pins_not_profile_names():
    payload = resolution_contract_payload(
        contract(
            review_mode="llm",
            metadata_json={
                "resolution_scoring_method": "configured_model",
                "learned_scorer_model_asset_id": "approved-model",
                "llm_judge_model": "codex-pinned",
            },
        )
    )
    assert payload["scoring_method"] == "configured_model"
    assert payload["resolution_model"]["model_asset_id"] == "approved-model"
    assert payload["categorical_scorer"] == "pinned_model"
    assert payload["llm_judge_model"] == "codex-pinned"
    assert payload["uncertain_pairs"] == "configured_Codex_judge"
    assert "hold_run" in payload["unavailable_pinned_model"]


def test_source_identity_scope_and_activation_gates_survive_agent_discovery():
    fragment = {"mapping_id": "saved-mapping", "source_declared_strategy": "deterministic_only"}
    row = contract(
        strategy="deterministic_only",
        identifier_role_config={
            "namespaces": [{"namespace": "roster_id", "role": "entity_unique"}]
        },
        composite_key_config={"keys": [{"name": "source_identity", "scope": "source_asset"}]},
        activation_gate_config={"fail_on_candidate_truncation": True},
        metadata_json={"source_definition_fragments": [fragment]},
    )
    payload = resolution_contract_payload(row)
    assert payload["identifier_role_config"] == row.identifier_role_config
    assert payload["composite_key_config"] == row.composite_key_config
    assert payload["source_definitions"] == [fragment]
    assert payload["activation_gate_config"] == row.activation_gate_config


def test_real_control_tool_exposes_effective_policy_and_source_selection_guidance(
    session_factory, db_session, project, admin_user
):
    db_session.add(
        contract(
            tenant_id=project.tenant_id,
            project_id=project.id,
            metadata_json={"resolution_profile": "structured_probabilistic"},
        )
    )
    malformed_configs = [
        {
            "enabled": True,
            "acknowledged_binary_entity_type": True,
            "comparisons": [{"field": "canonical_name"}],
            "match_threshold": None,
        },
        {
            "enabled": True,
            "acknowledged_binary_entity_type": True,
            "comparisons": [None],
        },
        {
            "enabled": True,
            "acknowledged_binary_entity_type": True,
            "comparisons": [{"field": "canonical_name"}],
            "match_threshold": 10**400,
        },
    ]
    for index, config in enumerate(malformed_configs):
        db_session.add(
            contract(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_type_name=f"person_invalid_{index}",
                metadata_json={"binary_fs_scorer": config},
            )
        )
    db_session.commit()
    tool = OntologyWorkspaceControlTool(
        session_factory, project.id, user_id=admin_user.id, auth_user=auth_user(admin_user)
    )
    payload = asyncio.run(tool.execute({"action": "list_resolution_contracts"}))
    assert "error" not in payload, payload
    assert payload["contracts"][0]["scoring_method"] == "categorical"
    assert len(payload["contracts"]) == 4
    for invalid in payload["contracts"][1:]:
        assert invalid["scoring_method"] == "invalid"
        assert invalid["configuration_error"]
    assert payload["options"]["profile_selects_scorer"] is False
    # Agents may enable FS only to order the review queue; applying its verdicts
    # stays operator-only.
    assert payload["options"]["binary_fs_agent_configurable"] == "decisions=propose only"
    assert payload["options"]["pair_review_options"] == ["all"]
    assert "contract ID/version" in payload["selection_guidance"]["per_source"]
    assert "M2 similarity is not a merge verdict" in payload["selection_guidance"]["semantic"]
    assert "blocked candidate pairs" in payload["selection_guidance"]["scale"]
    assert "canonical merges" in payload["selection_guidance"]["write_path"]
