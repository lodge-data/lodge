"""Bounded logical-edge SQL must hash the caller's selection, not walk an array."""

from __future__ import annotations

from backend.core.ontology.branch_visibility import main_namespace_ids_sql
from backend.core.ontology.logical_relationships import (
    network_relationships_sql,
    with_selected_relationship_bounds_sql,
)

_PARAM_ARRAY_PREDICATE = "= ANY(CAST(:relationship_ids AS uuid[]))"


def test_selected_edge_bounds_semi_join_the_materialized_selection() -> None:
    sql = with_selected_relationship_bounds_sql("SELECT 1 AS relationship_id, 0 AS lod_rank")

    assert "WITH network_selected_edges AS MATERIALIZED" in sql
    assert ":relationship_ids" not in sql
    assert _PARAM_ARRAY_PREDICATE not in sql
    for column in ("physical.id", "observation.id"):
        assert (
            "EXISTS (SELECT 1 FROM network_selected_edges selected_edge "
            f"WHERE selected_edge.relationship_id={column})"
        ) in sql
    assert (
        "bundle.relationship_ids && ARRAY(SELECT relationship_id FROM network_selected_edges)"
    ) in sql


def test_parameter_bounds_probe_bundle_ids_before_expanding_observations() -> None:
    sql = network_relationships_sql(bounded_ids=True)

    assert f"physical.id {_PARAM_ARRAY_PREDICATE}" in sql
    assert f"observation.id {_PARAM_ARRAY_PREDICATE}" in sql
    # The GIN probe runs owner-side: containment cannot drive an index under RLS.
    probe = " ".join(sql.split())
    assert (
        "FROM lodge_bundles_holding_relationships( :project_id, :tenant_id, "
        "CAST(:relationship_ids AS uuid[]) )"
    ) in probe
    assert "bundle.bundle_id = ANY(ARRAY(" in sql
    # Main's namespace values include merged member branches'.
    assert f"bundle.branch_scope_id = ANY(({main_namespace_ids_sql()} ||" in sql
    assert "network_selected_edges" not in sql


def test_unbounded_relation_has_no_id_bounds() -> None:
    sql = network_relationships_sql()

    assert ":relationship_ids" not in sql
    assert "network_selected_edges" not in sql


def test_owner_side_bounds_probe_the_bundle_index_directly() -> None:
    sql = network_relationships_sql(bounded_ids=True, owner_side=True)

    assert "lookup.relationship_ids @> ARRAY[wanted.id]" in sql
    assert "OFFSET 0" in sql
    assert "lodge_bundles_holding_relationships" not in sql
