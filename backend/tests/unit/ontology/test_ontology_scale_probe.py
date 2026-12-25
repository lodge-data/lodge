"""Coverage for ontology scale-probe diagnostics."""

from __future__ import annotations

import uuid

from backend.models.knowledge.identity_resolution import EntityResolutionContract
from backend.modules.ontology.scale_probe.diagnostics import (
    duplicate_identifier_actionability_summary,
    duplicate_identifier_risk_summary,
    with_identifier_resolution_risk,
)


def test_scale_probe_classifies_duplicate_identifier_risk_by_contract_role() -> None:
    contract_id = uuid.uuid4()
    contract = EntityResolutionContract(
        id=contract_id,
        project_id=uuid.uuid4(),
        entity_type_name="clinical_trial_site",
        strategy="deterministic_only",
        composite_key_config={
            "keys": [
                {
                    "name": "source_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "identifier", "namespace": "nct_id"},
                    ],
                }
            ]
        },
        metadata_json={"source_defined": True},
    )

    row = with_identifier_resolution_risk(
        {
            "entity_type": "clinical_trial_site",
            "namespace": "nct_id",
            "duplicate_blocks": 10,
            "duplicate_entities": 40,
            "largest_block": 8,
        },
        contract_lookup={"clinical_trial_site": contract},
        composite_key_stats_by_type={
            "clinical_trial_site": {
                "source_identity": {
                    "coverage_ratio": 1.0,
                    "candidate_pairs": 0,
                    "duplicate_blocks": 0,
                    "largest_duplicate_block": 0,
                }
            }
        },
    )

    assert row["contract_strategy"] == "deterministic_only"
    assert row["identifier_role"] is None
    assert row["has_entity_unique_composite_key"] is True
    assert row["source_defined_contract"] is True
    assert row["composite_key_status"] == "covered_by_unique_composite_key"
    assert row["composite_key_max_coverage_ratio"] == 1.0
    assert row["composite_key_candidate_pairs"] == 0
    assert row["resolution_risk"] == "contextual_or_composite_identifier"


def test_scale_probe_summarizes_duplicate_identifier_risk() -> None:
    summary = duplicate_identifier_risk_summary(
        [
            {
                "resolution_risk": "contextual_or_composite_identifier",
                "duplicate_blocks": 10,
                "duplicate_entities": 40,
            },
            {
                "resolution_risk": "entity_unique_duplicate_block",
                "duplicate_blocks": 2,
                "duplicate_entities": 5,
            },
            {
                "resolution_risk": "contextual_or_composite_identifier",
                "duplicate_blocks": 3,
                "duplicate_entities": 9,
            },
        ]
    )

    assert summary == [
        {
            "resolution_risk": "contextual_or_composite_identifier",
            "duplicate_blocks": 13,
            "duplicate_entities": 49,
        },
        {
            "resolution_risk": "entity_unique_duplicate_block",
            "duplicate_blocks": 2,
            "duplicate_entities": 5,
        },
    ]


def test_scale_probe_summarizes_duplicate_identifier_actionability() -> None:
    summary = duplicate_identifier_actionability_summary(
        [
            {
                "resolution_risk": "contextual_or_composite_identifier",
                "composite_key_status": "covered_by_unique_composite_key",
                "duplicate_blocks": 10,
                "duplicate_entities": 40,
            },
            {
                "resolution_risk": "contextual_or_composite_identifier",
                "composite_key_status": "covered_by_unique_composite_key",
                "duplicate_blocks": 2,
                "duplicate_entities": 5,
            },
            {
                "resolution_risk": "contextual_or_composite_identifier",
                "composite_key_status": "composite_key_duplicates_remaining",
                "duplicate_blocks": 1,
                "duplicate_entities": 4,
            },
        ]
    )

    assert summary == [
        {
            "resolution_risk": "contextual_or_composite_identifier",
            "composite_key_status": "covered_by_unique_composite_key",
            "duplicate_blocks": 12,
            "duplicate_entities": 45,
        },
        {
            "resolution_risk": "contextual_or_composite_identifier",
            "composite_key_status": "composite_key_duplicates_remaining",
            "duplicate_blocks": 1,
            "duplicate_entities": 4,
        },
    ]


def test_scale_probe_reports_remaining_composite_key_candidate_pressure() -> None:
    contract = EntityResolutionContract(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        entity_type_name="clinical_trial_site",
        strategy="deterministic_only",
        composite_key_config={
            "keys": [
                {
                    "name": "source_identity",
                    "role": "entity_unique",
                    "components": [
                        {"kind": "source_asset_id"},
                        {"kind": "identifier", "namespace": "nct_id"},
                    ],
                }
            ]
        },
    )

    row = with_identifier_resolution_risk(
        {
            "entity_type": "clinical_trial_site",
            "namespace": "nct_id",
            "duplicate_blocks": 3,
            "duplicate_entities": 9,
            "largest_block": 4,
        },
        contract_lookup={"clinical_trial_site": contract},
        composite_key_stats_by_type={
            "clinical_trial_site": {
                "other_source_identity": {
                    "coverage_ratio": 1.0,
                    "candidate_pairs": 0,
                    "duplicate_blocks": 0,
                    "largest_duplicate_block": 0,
                },
                "source_identity": {
                    "coverage_ratio": 1.0,
                    "candidate_pairs": 2,
                    "duplicate_blocks": 1,
                    "largest_duplicate_block": 3,
                }
            }
        },
    )

    assert row["resolution_risk"] == "contextual_or_composite_identifier"
    assert row["composite_key_status"] == "composite_key_duplicates_remaining"
    assert row["composite_key_candidate_pairs"] == 2
    assert row["composite_key_duplicate_blocks"] == 1
    assert row["composite_key_largest_duplicate_block"] == 3


def test_scale_probe_marks_duplicate_blocks_covered_by_cannot_links() -> None:
    contract = EntityResolutionContract(
        id=uuid.uuid4(),
        project_id=uuid.uuid4(),
        entity_type_name="publication",
        strategy="deterministic_only",
        hard_identifier_namespaces=["doi", "pmid"],
        metadata_json={"source_defined": True},
    )

    row = with_identifier_resolution_risk(
        {
            "entity_type": "publication",
            "namespace": "doi",
            "duplicate_blocks": 10,
            "duplicate_entities": 20,
            "largest_block": 2,
            "cannot_link_duplicate_blocks": 10,
        },
        contract_lookup={"publication": contract},
        cannot_link_counts_by_type={"publication": 0},
    )

    assert row["identifier_role"] == "entity_unique"
    assert row["latest_cannot_link_candidates"] == 0
    assert row["cannot_link_duplicate_blocks"] == 10
    assert row["resolution_risk"] == "cannot_link_conflict_block"
