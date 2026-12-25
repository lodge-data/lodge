from __future__ import annotations

import uuid
from types import SimpleNamespace

import pytest
from sqlmodel import Session

import backend.modules.ontology.identity_resolution as ir
import backend.modules.ontology.identity_resolution.candidates.candidates as resolution_candidates
import backend.modules.ontology.identity_resolution.runs.runs as resolution_runs
from backend.models.knowledge.entities import Entity
from backend.models.knowledge.identity_resolution import (
    EntityIdentifierClaim,
    EntityResolutionContract,
)
from backend.models.projects.projects import Project
from backend.modules.ontology.identity_resolution.candidates.scoring_backends import (
    RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
    PairResolutionResult,
)
from backend.modules.ontology.identity_resolution.candidates.source_contract_policy import (
    pair_allows_probabilistic_scoring,
    pair_hard_identifier_namespaces,
    pair_property_conflict_rules,
    wildcard_blocking_identifier_namespaces,
    wildcard_uses_concrete_source_contracts,
    wildcard_weak_identifier_namespaces,
)
from backend.modules.ontology.identity_resolution.outcomes import SAME_ENTITY, PairResolution


def _wildcard_contract():
    return SimpleNamespace(
        entity_type_name="*",
        hard_identifier_namespaces=["state_license_number", "cage_code"],
        weak_identifier_namespaces=["domain"],
        identifier_role_config={},
        cannot_link_rules=[],
        metadata_json={},
    )


def test_concrete_weak_role_overrides_wildcard_hard_role() -> None:
    contract = _wildcard_contract()
    concrete = {
        "food_facility": {
            "state_license_number": "weak_signal",
            "epa_frs_id": "weak_signal",
        }
    }

    hard = pair_hard_identifier_namespaces(
        contract=contract,
        left_entity_type="food_facility",
        right_entity_type="food_facility",
        roles_by_type=concrete,
    )

    assert hard == set()
    assert wildcard_weak_identifier_namespaces(contract, concrete) == {
        "domain",
        "epa_frs_id",
        "state_license_number",
    }
    assert wildcard_blocking_identifier_namespaces(contract, concrete) == {
        "cage_code",
        "domain",
        "epa_frs_id",
        "state_license_number",
    }


def test_concrete_hard_role_must_agree_for_both_endpoint_types() -> None:
    contract = _wildcard_contract()
    concrete = {
        "facility": {"cage_code": "entity_unique"},
        "organization": {"cage_code": "weak_signal"},
    }

    assert pair_hard_identifier_namespaces(
        contract=contract,
        left_entity_type="facility",
        right_entity_type="facility",
        roles_by_type=concrete,
    ) == {"cage_code"}
    assert (
        pair_hard_identifier_namespaces(
            contract=contract,
            left_entity_type="facility",
            right_entity_type="organization",
            roles_by_type=concrete,
        )
        == set()
    )


def test_wildcard_roles_remain_fallback_without_concrete_contracts() -> None:
    contract = _wildcard_contract()

    assert wildcard_uses_concrete_source_contracts(contract, {}) is False
    assert pair_hard_identifier_namespaces(
        contract=contract,
        left_entity_type="person",
        right_entity_type="person",
        roles_by_type={},
    ) == {"cage_code", "state_license_number"}


def test_wildcard_can_explicitly_score_deterministic_source_contracts() -> None:
    contract = _wildcard_contract()
    strategies = {"food_facility": "deterministic_only"}

    assert (
        pair_allows_probabilistic_scoring(
            contract=contract,
            left_entity_type="food_facility",
            right_entity_type="food_facility",
            strategies_by_type=strategies,
        )
        is False
    )

    contract.metadata_json = {"score_deterministic_source_contracts": True}
    assert (
        pair_allows_probabilistic_scoring(
            contract=contract,
            left_entity_type="food_facility",
            right_entity_type="food_facility",
            strategies_by_type=strategies,
        )
        is True
    )


def test_wildcard_source_strategy_override_does_not_score_disabled_types() -> None:
    contract = _wildcard_contract()
    contract.metadata_json = {"score_deterministic_source_contracts": True}

    assert (
        pair_allows_probabilistic_scoring(
            contract=contract,
            left_entity_type="food_facility",
            right_entity_type="organization",
            strategies_by_type={
                "food_facility": "deterministic_only",
                "organization": "disabled",
            },
        )
        is False
    )


def test_pair_property_rules_use_concrete_endpoint_contracts() -> None:
    contract = _wildcard_contract()
    city_rule = {
        "kind": "conflicting_property",
        "path": ["city"],
        "normalization": "location_name",
    }

    assert pair_property_conflict_rules(
        contract=contract,
        left_entity_type="food_facility",
        right_entity_type="food_facility",
        rules_by_type={"food_facility": [city_rule]},
    ) == [city_rule]


@pytest.mark.parametrize(
    (
        "candidate_street",
        "candidate_city",
        "same_source_asset",
        "concrete_strategy",
        "override_deterministic",
        "expected_auto_merge",
        "expected_cannot_link",
        "expected_source_asset_conflict",
        "expected_skipped",
    ),
    [
        ("100 Main Street", "Madison", False, "probabilistic_auto", False, 1, 0, False, 0),
        ("100 Main Street", "Madison", True, "probabilistic_auto", False, 0, 1, True, 0),
        ("900 State Street", "Milwaukee", False, "probabilistic_auto", False, 0, 1, False, 0),
        ("100 Main Street", "Madison", False, "deterministic_only", False, 0, 0, False, 1),
        ("100 Main Street", "Madison", False, "deterministic_only", True, 1, 0, False, 0),
    ],
)
def test_wildcard_run_honors_concrete_source_contract_before_cannot_link(
    db_session: Session,
    project: Project,
    monkeypatch: pytest.MonkeyPatch,
    candidate_street: str,
    candidate_city: str,
    same_source_asset: bool,
    concrete_strategy: str,
    override_deterministic: bool,
    expected_auto_merge: int,
    expected_cannot_link: int,
    expected_source_asset_conflict: bool,
    expected_skipped: int,
) -> None:
    first_source_asset_id = uuid.uuid4()
    second_source_asset_id = first_source_asset_id if same_source_asset else uuid.uuid4()
    facilities = [
        Entity(
            tenant_id=project.tenant_id,
            project_id=project.id,
            entity_type="food_facility",
            canonical_name="Acme Mobile Kitchen",
            aliases=[],
            properties={
                "state_license_number": license_number,
                "street_address": street,
                "city": city,
            },
            mention_count=1,
            source_asset_kind="datatable",
            source_asset_id=source_asset_id,
        )
        for license_number, street, city, source_asset_id in (
            ("BASE-100", "100 Main Street", "Madison", first_source_asset_id),
            (
                "MOBILE-200",
                candidate_street,
                candidate_city,
                second_source_asset_id,
            ),
        )
    ]
    concrete = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="food_facility",
        version=1,
        enabled=True,
        strategy=concrete_strategy,
        weak_identifier_namespaces=["state_license_number"],
        identifier_role_config={
            "namespaces": [
                {
                    "namespace": "state_license_number",
                    "role": "weak_signal",
                    "conflict_scope": "source_asset",
                }
            ]
        },
        cannot_link_rules=[
            {
                "kind": "conflicting_property",
                "path": ["city"],
                "normalization": "location_name",
            },
            {
                "kind": "conflicting_property",
                "path": ["street_address"],
                "normalization": "address",
            },
        ],
        activation_gate_config={"enabled": True},
    )
    wildcard = EntityResolutionContract(
        tenant_id=project.tenant_id,
        project_id=project.id,
        entity_type_name="*",
        version=1,
        enabled=True,
        strategy="probabilistic_auto",
        hard_identifier_namespaces=["state_license_number"],
        splink_blocking_config={
            "max_block_size": 10,
            "max_candidate_pairs": 100,
            "allow_sql_only_blocking": True,
        },
        candidate_storage_policy={"retain_decision_candidates": True},
        activation_gate_config={
            "enabled": True,
            "source_definition_required": False,
            "fail_on_candidate_truncation": True,
        },
        metadata_json={
            "application_policy": "auto_apply_all_schema_valid_m3_decisions",
            "score_deterministic_source_contracts": override_deterministic,
        },
    )
    db_session.add_all([*facilities, concrete, wildcard])
    db_session.commit()
    namespace = next(
        item
        for item in ir.seed_identity_namespaces(db_session, tenant_id=project.tenant_id)
        if item.name == "state_license_number"
    )
    db_session.add_all(
        [
            EntityIdentifierClaim(
                tenant_id=project.tenant_id,
                project_id=project.id,
                entity_id=facility.id,
                entity_type_name=facility.entity_type,
                namespace_id=namespace.id,
                namespace_name=namespace.name,
                raw_value=str(facility.properties["state_license_number"]),
                normalized_value=ir.normalize_identifier_value(
                    namespace.name,
                    facility.properties["state_license_number"],
                ),
                source_asset_kind=facility.source_asset_kind,
                source_asset_id=facility.source_asset_id,
            )
            for facility in facilities
        ]
    )
    db_session.commit()

    monkeypatch.setattr(resolution_candidates, "learned_scorer_remote_url", lambda: "http://m3")
    monkeypatch.setattr(
        resolution_candidates,
        "learned_scorer_model_path",
        lambda _contract: "m3",
    )
    monkeypatch.setattr(
        resolution_candidates,
        "learned_scorer_render_version",
        lambda _contract: 1,
    )
    monkeypatch.setattr(
        resolution_candidates,
        "validate_remote_scorer_contract",
        lambda *_args: {},
    )
    monkeypatch.setattr(
        resolution_candidates,
        "remote_scorer_outcome_thresholds",
        lambda *_args: {},
    )
    monkeypatch.setattr(
        resolution_candidates,
        "run_learned_pair_scores",
        lambda **kwargs: PairResolutionResult(
            outcomes={
                key: PairResolution(SAME_ENTITY, 0.99, "same named premises")
                for key in kwargs["pair_keys"]
            },
            scoring_backend=RESOLUTION_ENGINE_LEARNED_CROSS_ENCODER,
        ),
    )
    monkeypatch.setattr(resolution_runs, "adjudicator_available", lambda _session: True)

    result = ir.run_contract_resolution(
        db_session,
        tenant_id=project.tenant_id,
        project_id=project.id,
        contract_id=wildcard.id,
    )

    assert result.run.counts["cannot_link"] == expected_cannot_link
    assert result.run.counts["auto_merge"] == expected_auto_merge
    assert result.run.counts["candidate_pairs_skipped_source_contract"] == expected_skipped
    if expected_skipped:
        assert result.candidates == []
        return
    if expected_source_asset_conflict:
        conflict = result.candidates[0].evidence["conflicts"][0]
        assert conflict["namespace"] == "state_license_number"
        assert conflict["scope"] == "source_asset"
        assert conflict["source_asset_id"] == str(first_source_asset_id)
    else:
        assert result.candidates[0].evidence["conflicts"] == []
    if expected_cannot_link:
        expected_property_conflicts = (
            ["city", "street_address"] if candidate_city == "Milwaukee" else []
        )
        assert result.candidates[0].evidence["property_conflicts"] == (expected_property_conflicts)
    else:
        assert result.candidates[0].evidence["outcome"] == SAME_ENTITY
