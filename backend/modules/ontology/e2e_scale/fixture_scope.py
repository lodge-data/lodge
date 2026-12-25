"""Current-run source fixture validation for ontology scale harnesses."""

from __future__ import annotations

from typing import Any

from backend.modules.ontology.stress_fixture import OntologyStressFixtureConfig


def fixture_scope_validation(
    *,
    config: OntologyStressFixtureConfig,
    fixture: dict[str, Any],
) -> dict[str, Any]:
    actual = dict(fixture.get("counts") or {})
    expected = _expected_fixture_counts(config)
    return {
        "enabled": True,
        "batch_tag": config.batch_tag,
        "source_asset_kind": fixture.get("source_asset_kind"),
        "source_asset_id": fixture.get("source_asset_id"),
        "actual": actual,
        "expected": expected,
    }


def _expected_fixture_counts(config: OntologyStressFixtureConfig) -> dict[str, int]:
    author_rows = config.author_groups * config.author_duplicates
    publication_rows = config.publication_groups * config.publication_duplicates
    institution_rows = config.institution_groups * config.institution_duplicates
    probabilistic_rows = config.probabilistic_groups * config.probabilistic_duplicates
    relationship_rows = config.relationships * 3 + config.derived_mentions
    return {
        "entities": (
            author_rows
            + publication_rows
            + institution_rows
            + config.derived_mentions
            + probabilistic_rows
        ),
        "entity_contributions": (
            author_rows
            + publication_rows
            + institution_rows
            + config.derived_mentions
            + probabilistic_rows
        ),
        "identifier_claims": (
            author_rows + publication_rows * 2 + institution_rows + probabilistic_rows
        ),
        "relationships": relationship_rows,
        "relationship_contributions": relationship_rows,
    }


__all__ = ["fixture_scope_validation"]
