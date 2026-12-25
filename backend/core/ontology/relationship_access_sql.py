"""Canonical relationship requirements for physical rows and bundled slots."""

from backend.core.ontology.branch_visibility import same_scope_sql


def bundled_observation_visible_sql(alias: str = "observation") -> str:
    """Whether the viewer may read one bundled observation, as for a physical edge.

    A physical ``entity_relationships`` row is readable when its combined
    requirement (its own, both endpoints') is visible and neither it nor an
    endpoint is held. Row-level security applies the source endpoint's part to
    the bundle row; a bundle row holds many observations, so the per-slot part
    (``access_tuple_id`` from ``bundle.access_tuple_ids``) is tested here. Work
    that runs outside row-level security (system workers) reads every slot.
    """
    return f"""((SELECT NOT row_security_active('public.tabular_relationship_bundles'))
        OR (({alias}.access_tuple_id IS NULL OR {alias}.access_tuple_id = ANY(ARRAY(
                SELECT tuple_id FROM public.principal_visible_tuples)))
            AND {alias}.id <> ALL(ARRAY(SELECT public.lodge_access_held_ids('relationship')))
            AND {alias}.target_id <> ALL(ARRAY(SELECT public.lodge_access_held_ids('entity')))))"""


def bundle_source_row_exists_sql(alias: str, *, project: str, tenant: str) -> str:
    """Whether bundle ``alias``'s source row has published its entity contribution.

    A bundle is exposed only after that contribution commits, so a failed
    materialization batch never shows a partial graph. Expressions are
    builder-owned SQL, never request values.
    """
    scope = same_scope_sql(
        "source_row.project_branch_id",
        f"{alias}.project_branch_id",
        left_table="entity_tabular_contributions",
        right_table="tabular_relationship_bundles",
    )
    return f"""EXISTS (
              SELECT 1 FROM entity_tabular_contributions source_row
              WHERE source_row.project_id={project}
                AND (source_row.tenant_id={tenant}
                     OR ({tenant} IS NULL AND source_row.tenant_id IS NULL))
                AND {scope}
                AND source_row.mapping_id={alias}.mapping_id
                AND source_row.entity_id={alias}.source_entity_id
                AND source_row.row_key={alias}.row_key AND source_row.relationship_id IS NULL
          )"""


def network_relationship_access_sql(
    *, projection_scope: bool = False, bounded_ids: bool = True, owner_side: bool = False
) -> str:
    """Return canonical readable relationship IDs and their effective requirements.

    Admission bounds IDs before expanding bundle slots. Branch overlays and
    per-slot RLS are applied before bundle observations supersede physical rows.
    A logical relationship is open only when every retained observation is open.
    ``owner_side`` marks SQL rendered into a definer function.
    """
    from backend.core.ontology.logical_relationships import (
        _canonical_observations_sql,
        _relationship_candidates_sql,
    )

    candidates = _relationship_candidates_sql(
        projection_scope=projection_scope,
        bounded_ids=bounded_ids,
        access_only=True,
        owner_side=owner_side,
    )
    return f"""{_canonical_observations_sql(candidates)}
    SELECT id, array_remove(array_agg(DISTINCT access_tuple_id), NULL) AS requirements,
           bool_and(access_tuple_id IS NULL) AS is_open
    FROM observations GROUP BY id
    """
