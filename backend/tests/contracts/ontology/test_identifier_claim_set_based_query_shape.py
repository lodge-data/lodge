"""Structural contract for the bounded generic identifier-claim writer."""

from __future__ import annotations

import inspect

from backend.modules.ontology.identity_resolution.claims import set_based, warm_coverage


def test_set_based_insert_uses_scalar_gate_without_wide_row_spooling() -> None:
    source = inspect.getsource(set_based.try_backfill_flat_configured_property_claims)

    assert "eligibility AS MATERIALIZED" in source
    assert "CROSS JOIN eligibility" in source
    assert "candidates AS MATERIALIZED" not in source
    assert "OVER (" not in source
    assert "RETURNING" not in source
    # Eligibility, insert, and a narrow post-insert count certify the cold
    # result without returning or materializing every inserted entity id.
    assert source.count("FROM entities entity") == 3


def test_cold_numeric_claims_require_python_exact_integer_text() -> None:
    source = inspect.getsource(set_based.try_backfill_flat_configured_property_claims)

    assert "certified.nested_identity_column IS NULL" in source
    assert "extracted.raw_value ~ '^-?(0|[1-9][0-9]*)$'" in source


def test_warm_coverage_certifies_entities_once_without_per_claim_lookups() -> None:
    source = inspect.getsource(warm_coverage.has_exact_warm_claim_coverage)

    assert "reason=no_claim" in source
    assert "SELECT EXISTS" in source
    assert "entity_shadows AS MATERIALIZED" in source
    assert "LEFT JOIN entity_shadows shadow" in source
    assert "visible_entity_certificates AS MATERIALIZED" in source
    assert source.count("FROM entities entity") == 1
    assert "FROM visible_entity_certificates entity" in source
    assert "LEFT JOIN entity_identifier_claims warm_claim" in source
    assert "count(warm_claim.id)" in source
    assert "SELECT entity_row.*" not in source
    assert "OFFSET 0" not in source
    assert source.count("FROM project_branch_changes branch_change") == 1
    assert "entity.properties AS" not in source
    assert "entity.*" not in source
    assert "GROUP BY duplicate_claim.entity_id" in source
    assert "count(DISTINCT" not in source
    assert "RETURNING" not in source
    assert source.count("GROUP BY") == 2
