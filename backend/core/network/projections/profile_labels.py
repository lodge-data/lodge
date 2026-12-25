"""The projection readers' entity label join, scoped to the projection's branch.

``entity_profiles`` is branch-scoped: a branch that edits a profile gets its own
row beside Main's. The branch select hook only rewrites ORM statements, so a raw
``LEFT JOIN entity_profiles`` matches both rows and returns the node twice.

A duplicated node is not a cosmetic problem for a packed artifact. It shifts
every later node index away from the numbering the edge selection computed, and
it makes the packed node count disagree with ``projection.node_count`` -- which
is exactly what ``matching.py`` compares, so the artifact is rejected as stale
the moment it is written and rebuilt forever. A branch with
such profiles shows a graph pane that spins on a fresh projection.

Scope comes from the projection row rather than ``:current_project_branch_id``
because these statements are read by workers packing one projection, and the
projection already names the branch it belongs to.
"""

from __future__ import annotations

from backend.core.ontology.branch_visibility import main_owned_sql

PROJECTION_BRANCH_SCALAR = (
    "(SELECT scope.project_branch_id FROM network_graph_projections scope "
    "WHERE scope.id = :projection_id)"
)


def projection_profile_label_join_sql(
    *,
    entity_alias: str = "e",
    alias: str = "ep",
    open_only: bool = False,
) -> str:
    """Join one profile row per entity: the branch's if it has one, else Main's."""

    open_profile = "AND profile.access_tuple_id IS NULL" if open_only else ""
    return f"""
        LEFT JOIN LATERAL (
            SELECT profile.display_name
            FROM entity_profiles profile
            WHERE profile.tenant_id = {entity_alias}.tenant_id
              AND profile.project_id = {entity_alias}.project_id
              AND profile.entity_id = {entity_alias}.id
              {open_profile}
              AND ({main_owned_sql("profile", table="entity_profiles")}
                   OR profile.project_branch_id = {PROJECTION_BRANCH_SCALAR})
            ORDER BY profile.project_branch_id NULLS LAST
            LIMIT 1
        ) {alias} ON TRUE
"""


__all__ = ["PROJECTION_BRANCH_SCALAR", "projection_profile_label_join_sql"]
