"""Mapping contracts for source-defined semantic stress fixtures."""

from __future__ import annotations

from typing import Any

from backend.models.knowledge.identity_resolution import RESOLUTION_STRATEGY_DETERMINISTIC_ONLY
from backend.models.tables.tabular_ontology import TabularOntologyMapping
from backend.modules.ontology.stress_fixture.sql import (
    STRESS_AUTHOR,
    STRESS_AUTHORSHIP_FACT,
    STRESS_PUBLICATION,
)


def author_mapping_config() -> dict[str, Any]:
    return {
        "entity_type": STRESS_AUTHOR,
        "display_name": "Stress Author",
        "identity_columns": ["orcid"],
        "name_column": "display_name",
        "property_provenance_mode": "row",
        "property_mappings": [
            {"property": "orcid", "column": "orcid", "type": "string"},
            {"property": "author_group", "column": "author_group", "type": "number"},
        ],
        "relationship_mappings": [],
        "semantic_fact_lifts": [],
        "identity_resolution": {
            "strategy": RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            "identifier_claims": [
                {"namespace": "orcid", "column": "orcid", "role": "entity_unique"}
            ],
        },
    }


def publication_mapping_config() -> dict[str, Any]:
    return {
        "entity_type": STRESS_PUBLICATION,
        "display_name": "Stress Publication",
        "identity_columns": ["doi"],
        "name_column": "title",
        "property_provenance_mode": "row",
        "property_mappings": [
            {"property": "doi", "column": "doi", "type": "string"},
            {"property": "publication_group", "column": "publication_group", "type": "number"},
        ],
        "relationship_mappings": [],
        "semantic_fact_lifts": [],
        "identity_resolution": {
            "strategy": RESOLUTION_STRATEGY_DETERMINISTIC_ONLY,
            "identifier_claims": [{"namespace": "doi", "column": "doi", "role": "entity_unique"}],
        },
    }


def fact_mapping_config(
    *,
    author_mapping: TabularOntologyMapping,
    publication_mapping: TabularOntologyMapping,
) -> dict[str, Any]:
    return {
        "entity_type": STRESS_AUTHORSHIP_FACT,
        "display_name": "Stress Authorship Fact",
        "identity_columns": ["fact_key"],
        "name_column": "work_title",
        "property_provenance_mode": "row",
        "property_mappings": [
            {"property": "publication_year", "column": "publication_year", "type": "number"},
            {"property": "evidence_weight", "column": "evidence_weight", "type": "number"},
            {"property": "source_url", "column": "source_url", "type": "url"},
        ],
        "relationship_mappings": [
            {
                "relationship_type": "stress_fact_author",
                "source_columns": ["author_orcid"],
                "target_mapping_id": str(author_mapping.id),
                "target_identity_columns": ["orcid"],
                "target_entity_type": STRESS_AUTHOR,
            },
            {
                "relationship_type": "stress_fact_publication",
                "source_columns": ["publication_doi"],
                "target_mapping_id": str(publication_mapping.id),
                "target_identity_columns": ["doi"],
                "target_entity_type": STRESS_PUBLICATION,
            },
        ],
        "semantic_fact_lifts": [
            {
                "key": "stress_authored_publication",
                "endpoint_roles": {
                    "author": {
                        "relationship_type": "stress_fact_author",
                        "entity_type": STRESS_AUTHOR,
                    },
                    "publication": {
                        "relationship_type": "stress_fact_publication",
                        "entity_type": STRESS_PUBLICATION,
                    },
                },
                "relationships": [
                    {
                        "relationship_type": "stress_semantic_authored",
                        "from_role": "author",
                        "to_role": "publication",
                        "from_entity_type": STRESS_AUTHOR,
                        "to_entity_type": STRESS_PUBLICATION,
                    }
                ],
                "fact_property_mappings": [
                    {"property": "publication_year", "source_property": "publication_year"},
                    {"property": "evidence_weight", "source_property": "evidence_weight"},
                    {"property": "source_url", "source_property": "source_url"},
                ],
            }
        ],
        "identity_resolution": {"enabled": False},
    }


__all__ = [
    "author_mapping_config",
    "fact_mapping_config",
    "publication_mapping_config",
]
