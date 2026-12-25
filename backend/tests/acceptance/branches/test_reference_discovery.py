"""The dangling-reference invariant sees every column production broke on.

``references.py`` finds entity and relationship references from the catalog,
not from a list. This pins that the discovery reaches the columns that held
working-copy ids after a legacy merge, constrained or not, caches included.
"""

from __future__ import annotations

from sqlmodel import Session

from backend.modules.project_branches.main_references import EXEMPT, discover_references

MUST_COVER = {
    ("entity_graph_effective_memberships", "canonical_entity_id", "entities"),
    ("entity_graph_effective_memberships", "member_entity_id", "entities"),
    ("entity_graph_revision_memberships", "canonical_entity_id", "entities"),
    ("entity_graph_revision_memberships", "member_entity_id", "entities"),
    ("tabular_relationship_bundles", "target_entity_ids", "entities"),
    ("tabular_relationship_bundles", "source_entity_id", "entities"),
    ("tabular_relationship_bundles", "relationship_ids", "entity_relationships"),
    ("entity_timeseries_cache", "entity_id", "entities"),
    ("entity_timeseries_source_cache", "entity_id", "entities"),
    ("entity_resolution_candidates", "candidate_entity_id", "entities"),
    ("entity_resolution_decisions", "winner_entity_id", "entities"),
    ("ontology_graph_fact_proposals", "target_entity_id", "entities"),
    ("entity_relationships", "from_entity_id", "entities"),
    ("asset_edges", "upstream_id", "entities"),
    ("asset_materializations", "asset_id", "entities"),
}


def test_discovery_covers_the_columns_production_broke_on(db_session: Session) -> None:
    found = {(ref.table, ref.column, ref.target): ref for ref in discover_references(db_session)}
    assert not MUST_COVER - set(found), sorted(MUST_COVER - set(found))
    assert found[("tabular_relationship_bundles", "target_entity_ids", "entities")].is_array
    assert found[("asset_edges", "upstream_id", "entities")].kind_column == "upstream_kind"
    assert ("entity_graph_revision_elections", "survivor_entity_id") in EXEMPT
    assert ("entity_graph_revision_elections", "survivor_entity_id", "entities") not in found
    assert ("entity_search_terms", "entity_id") in EXEMPT
    assert ("entity_search_terms", "entity_id", "entities") not in found
    assert all(reason for reason in EXEMPT.values())
