"""Large branch cohorts keep indexed change lookups instead of one giant OR."""

from backend.modules.ontology.entity_branch_scope import entity_branch_scope_sql


def test_large_branch_scope_joins_each_indexable_identity_column() -> None:
    scope = entity_branch_scope_sql(
        current_branch_selected=True,
        set_based_entity_scope=True,
        entity_ids_param="entity_ids",
    )

    sql = "\n".join(scope.ctes)
    assert "branch_requested_entities AS MATERIALIZED" in sql
    assert "branch_change.resource_id = requested.entity_id" in sql
    assert "branch_change.logical_resource_id = requested.entity_id" in sql
    assert "resource_id = ANY" not in sql
    assert "logical_resource_id = ANY" not in sql


def test_small_branch_scope_keeps_correlated_overlay_lookup() -> None:
    scope = entity_branch_scope_sql(
        current_branch_selected=True,
        set_based_entity_scope=False,
        entity_ids_param="entity_ids",
    )

    assert scope.ctes == ()
    assert "branch_change.logical_resource_id = entity_row.id" in scope.entity_predicate
