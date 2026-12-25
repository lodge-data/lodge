"""Semantic fact-lift summary coverage for ontology path audits."""

from __future__ import annotations

from backend.modules.ontology.e2e_path_audit.projection.semantic import (
    _non_llm_counts_from_relationship_summary,
    _semantic_fact_lift_summary,
)


def test_semantic_fact_lift_summary_rolls_up_outputs_and_gaps() -> None:
    summary = _semantic_fact_lift_summary(
        configured=[
            {
                "active_mappings": 2,
                "semantic_fact_lifts": 3,
            }
        ],
        contributions=[
            {
                "relationship_type": "authored",
                "contributions": 6,
                "edges": 4,
                "reinforced_support_contributions": 2,
                "duplicate_support_contributions": 2,
                "unbound_contributions": 1,
                "evidence_located": 5,
            }
        ],
        missing_outputs=[{"fact_entity_type": "authorship"}],
        opportunities=[
            {
                "fact_entity_type": "coauthorship_edge",
                "latest_materialized_rows": 11,
            }
        ],
    )

    assert summary == {
        "configured_active_mappings": 2,
        "configured_lifts": 3,
        "relationship_types": 1,
        "contributions": 6,
        "edges": 4,
        "reinforced_support_contributions": 2,
        "duplicate_support_contributions": 2,
        "unbound_contributions": 1,
        "evidence_located": 5,
        "missing_evidence_locators": 1,
        "evidence_coverage_ratio": 0.833333,
        "evidence_summarized": 0,
        "missing_evidence_summaries": 6,
        "evidence_summary_coverage_ratio": 0.0,
        "edge_materialization_ratio": 1.0,
        "distinct_edge_materialization_ratio": 0.666667,
        "configured_fact_types_without_outputs": 1,
        "source_defined_lift_opportunity_fact_types": 1,
        "source_defined_lift_opportunity_rows": 11,
    }


def test_non_llm_summary_reuse_requires_untruncated_relationship_summary() -> None:
    summary = [
        {
            "projector_key": "tabular_relationship_join",
            "relationship_type": "authored",
            "contributions": 6,
            "supported_edges": 4,
            "unbound_contributions": 1,
        },
        {
            "projector_key": "llm_document_projector",
            "relationship_type": "mentions",
            "contributions": 99,
            "supported_edges": 99,
            "unbound_contributions": 0,
        },
    ]

    assert _non_llm_counts_from_relationship_summary(summary, limit=50) == [
        {
            "projector_key": "tabular_relationship_join",
            "relationship_type": "authored",
            "contributions": 6,
            "edges": 4,
            "unbound_contributions": 1,
            "reinforced_support_contributions": 1,
            "duplicate_support_contributions": 1,
        }
    ]
    assert _non_llm_counts_from_relationship_summary(summary, limit=2) is None
