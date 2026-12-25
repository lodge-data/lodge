"""Scoped physical and bundled relationships for network projection readers.

A relationship is one logical edge even when several source rows observe it.
Evidence stays in its source tables; graph time bounds are the observation hull,
with a missing bound meaning unbounded, matching the bundle reader contract.
"""

from __future__ import annotations

from collections.abc import Callable

from backend.core.ontology.branch_scope import branch_resource_overlay_predicate_sql
from backend.core.ontology.branch_visibility import (
    main_owned_sql,
    same_scope_sql,
    visible_namespace_ids_sql,
)
from backend.core.ontology.branch_visibility_arms import visible_rows_sql
from backend.core.ontology.relationship_access_sql import (
    bundle_source_row_exists_sql,
    bundled_observation_visible_sql,
)

NETWORK_RELATIONSHIP_CONTRACT = "physical-and-bundled-v1"


SELECTED_EDGES_RELATION = "network_selected_edges"
SELECTED_EDGE_BOUNDS_RELATION = "network_selected_edge_bounds"


def selected_bundle_ids_sql(
    *,
    project: str = ":project_id",
    tenant: str = ":tenant_id",
    branch: str = ":current_project_branch_id",
    owner_side: bool = False,
) -> str:
    """Probe each requested edge through GIN, then fetch exact bundle primary keys.

    Scope expressions are owned by SQL builders, never request text. Array
    containment is not leakproof, so under row-level security the GIN probe
    runs in the owner-side ``lodge_bundles_holding_relationships`` (migration
    0847), which returns bundle ids only; the bundles themselves are still read
    here under the caller's policies. ``owner_side`` SQL already runs as the
    owner (inside a definer function) and probes the index directly. OFFSET 0
    keeps each per-id probe from flattening into a full bundle scan.
    """
    if owner_side:
        held = f"""
            SELECT DISTINCT matched.bundle_id
            FROM unnest(CAST(:relationship_ids AS uuid[])) AS wanted(id)
            CROSS JOIN LATERAL (
                SELECT lookup.bundle_id FROM tabular_relationship_bundles lookup
                WHERE lookup.relationship_ids @> ARRAY[wanted.id]
                  AND lookup.project_id = {project}
                  AND (lookup.tenant_id = {tenant}
                       OR ({tenant} IS NULL AND lookup.tenant_id IS NULL))
                OFFSET 0
            ) matched"""
    else:
        held = f"""
            SELECT held.bundle_id
            FROM lodge_bundles_holding_relationships(
                {project}, {tenant}, CAST(:relationship_ids AS uuid[])
            ) AS held(bundle_id)"""
    return f"""
        AND bundle.bundle_id = ANY(ARRAY({held}
        ))
        AND bundle.branch_scope_id = ANY({visible_namespace_ids_sql(branch)})
    """


def _relationship_candidates_sql(
    *,
    projection_scope: bool = False,
    bounded_ids: bool = False,
    selected_edges: bool = False,
    signature_only: bool = False,
    bounds_only: bool = False,
    indexed_selection: bool = False,
    projection_only: bool = False,
    access_only: bool = False,
    incident: bool = False,
    owner_side: bool = False,
) -> str:
    """Return a SELECT relation; every scope expression is owned here, never user SQL.

    ``bounded_ids`` bounds candidates to the ``:relationship_ids`` array parameter.
    ``selected_edges`` bounds them to the caller's materialized
    ``network_selected_edges`` relation through semi-joins so the planner hashes
    the selection once instead of walking an array per physical row and per
    unnested bundle observation; the GIN ``&&`` prefilter still skips bundles
    that hold no selected edge.
    """
    scope = (
        "SELECT project_id, tenant_id, project_branch_id AS branch_id "
        "FROM network_graph_projections WHERE id=:projection_id"
        if projection_scope
        else "SELECT CAST(:project_id AS uuid) AS project_id, "
        "CAST(:tenant_id AS uuid) AS tenant_id, "
        "CAST(:current_project_branch_id AS uuid) AS branch_id"
    )
    if selected_edges:
        ids_array = f"ARRAY(SELECT relationship_id FROM {SELECTED_EDGES_RELATION})"

        def id_bound(column: str) -> str:
            return (
                f"AND EXISTS (SELECT 1 FROM {SELECTED_EDGES_RELATION} selected_edge "
                f"WHERE selected_edge.relationship_id={column})"
            )
    else:
        ids_array = "CAST(:relationship_ids AS uuid[])"

        def id_bound(column: str) -> str:
            return f"AND {column} = ANY({ids_array})"

    bounded = bounded_ids or selected_edges
    physical_ids = id_bound("physical.id") if bounded else ""
    bundle_ids = f"AND bundle.relationship_ids && {ids_array}" if bounded else ""
    if selected_edges and indexed_selection:
        # A full export stages its selection with an ID index. Exact probes
        # avoid constructing a multi-million-ID array for the bundle GIN tree.
        bundle_ids = (
            "AND EXISTS (SELECT 1 FROM unnest(bundle.relationship_ids) candidate_id "
            f"WHERE EXISTS (SELECT 1 FROM {SELECTED_EDGES_RELATION} selected_id "
            "WHERE selected_id.relationship_id=candidate_id))"
        )
    observation_ids = id_bound("observation.id") if bounded else ""
    # A signature has a fixed scope; expose those bounds to each table's planner
    # instead of joining the wide reader's reusable scope relation.
    project = ":project_id" if signature_only else "scope.project_id"
    tenant = ":tenant_id" if signature_only else "scope.tenant_id"
    branch = ":current_project_branch_id" if signature_only else "scope.branch_id"
    scope_cte = "" if signature_only else f"scope AS ({scope}),"
    scope_join = "" if signature_only else "CROSS JOIN scope"
    if bounded_ids and not selected_edges:
        bundle_ids = selected_bundle_ids_sql(
            project="(SELECT project_id FROM scope)" if projection_scope else ":project_id",
            tenant="(SELECT tenant_id FROM scope)" if projection_scope else ":tenant_id",
            branch="(SELECT branch_id FROM scope)"
            if projection_scope
            else ":current_project_branch_id",
            owner_side=owner_side,
        )

    if incident:

        def incident_bound(source: str, target: str) -> str:
            return (
                f"AND ((:direction IN ('outgoing','both') AND {source}=ANY(:frontier_ids)) "
                f"OR (:direction IN ('incoming','both') AND {target}=ANY(:frontier_ids)))"
            )

        physical_ids += incident_bound("physical.from_entity_id", "physical.to_entity_id")
        bundle_ids += (
            "AND ((:direction IN ('outgoing','both') "
            "AND bundle.source_entity_id=ANY(:frontier_ids)) "
            "OR (:direction IN ('incoming','both') AND bundle.target_entity_ids && :frontier_ids))"
        )
        observation_ids += incident_bound("bundle.source_entity_id", "observation.target_id")

    def tenant_check(alias: str) -> str:
        if signature_only:
            return (
                f"(({tenant} IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id={tenant})"
            )
        return f"{alias}.tenant_id IS NOT DISTINCT FROM {tenant}"

    physical_columns = (
        "physical.id, physical.project_branch_id, physical.updated_at, false AS bundled"
        if signature_only
        else """physical.id, physical.created_at, physical.updated_at,
               physical.tenant_id, physical.project_id, physical.project_branch_id,
               physical.from_entity_id, physical.to_entity_id, physical.relationship_type,
               physical.properties::jsonb AS properties, physical.confidence,
               physical.review_status, physical.source_asset_kind, physical.source_asset_id,
               physical.projection_run_id, physical.projector_id, physical.write_scope,
               physical.source_materialization_id, physical.source_locator, physical.output_locator,
               physical.valid_from, physical.valid_to, false AS bundled,
               physical.id::text AS observation_key"""
    )
    bundle_columns = (
        "observation.id, bundle.project_branch_id, "
        "greatest(bundle.updated_at,mapping.updated_at,governance.updated_at), true AS bundled"
        if signature_only
        else """observation.id, bundle.created_at,
               greatest(bundle.updated_at, mapping.updated_at, governance.updated_at),
               bundle.tenant_id, bundle.project_id, bundle.project_branch_id,
               bundle.source_entity_id, observation.target_id,
               mapping.mapping_config->'relationship_mappings'->observation.ordinal
                   ->>'relationship_type',
               (COALESCE(governance.properties::jsonb, '{}'::jsonb) - '_inferred')
                 || jsonb_build_object('_tabular', jsonb_build_object(
                   'mapping_id',bundle.mapping_id::text,'row_key',bundle.row_key,
                   'projector_key','tabular_relationship_join')),
               governance.confidence, coalesce(governance.review_status, 'accepted')::varchar,
               projection.source_asset_kind, projection.source_asset_id,
               projection.id, projection.projector_id, projection.write_scope,
               projection.source_materialization_id, projection.source_locator, NULL::jsonb,
               observation.valid_from, observation.valid_to, true, bundle.bundle_id::text"""
    )
    if bounds_only:
        physical_columns = (
            "physical.id, physical.project_branch_id, physical.valid_from, "
            "physical.valid_to, false AS bundled"
        )
        bundle_columns = (
            "observation.id, bundle.project_branch_id, observation.valid_from, "
            "observation.valid_to, true AS bundled"
        )
    if projection_only:
        # The graph staging table consumes only topology, review state and
        # the inference marker. Keep full properties/provenance in the normal
        # reader; constructing those documents per observation and sorting
        # them through deduplication adds no information to graph staging.
        physical_columns = """
            physical.id, physical.updated_at, physical.tenant_id, physical.project_id,
            physical.project_branch_id, physical.from_entity_id, physical.to_entity_id,
            physical.relationship_type,
            CASE WHEN (physical.properties -> '_inferred') IS NOT NULL
                 THEN '{"_inferred": true}'::jsonb ELSE '{}'::jsonb END AS properties,
            physical.review_status, false AS bundled, physical.id::text AS observation_key
        """
        bundle_columns = """
            observation.id, greatest(bundle.updated_at,mapping.updated_at,governance.updated_at),
            bundle.tenant_id, bundle.project_id, bundle.project_branch_id,
            bundle.source_entity_id, observation.target_id,
            mapping.mapping_config->'relationship_mappings'->observation.ordinal
                ->>'relationship_type',
            '{}'::jsonb, coalesce(governance.review_status,'accepted')::varchar,
            true, bundle.bundle_id::text
        """
    if access_only:
        physical_columns = (
            "physical.id, physical.project_branch_id, physical.access_tuple_id, false AS bundled"
        )
        bundle_columns = (
            "observation.id, bundle.project_branch_id, observation.access_tuple_id, true AS bundled"
        )
    bundled_source = bundled_relationship_observations_sql(
        project=project,
        tenant=tenant,
        branch=branch,
        tenant_check=tenant_check,
        joins=scope_join,
        bounds=f"{bundle_ids} {observation_ids}",
        rows_branch=None if signature_only else "(SELECT branch_id FROM scope)",
        rows_project=":project_id" if signature_only else "(SELECT project_id FROM scope)",
    )
    return f"""
    WITH {scope_cte} candidates AS (
        SELECT {physical_columns}
        FROM entity_relationships physical {scope_join}
        WHERE physical.project_id={project}
          AND {tenant_check("physical")}
          AND ({main_owned_sql("physical", table="entity_relationships")}
               OR physical.project_branch_id={branch})
          {physical_ids}
        UNION ALL
        SELECT {bundle_columns}
        {bundled_source}
    )
    """


def bundled_relationship_observations_sql(
    *,
    project: str,
    tenant: str,
    branch: str,
    tenant_check: Callable[[str], str],
    joins: str = "",
    bounds: str = "",
    rows_branch: str | None = None,
    rows_project: str | None = None,
    rows: str | None = None,
) -> str:
    """Return the FROM/WHERE clause selecting every visible bundled observation.

    The clause exposes ``bundle``, its ``mapping`` and relationship
    ``projection`` run, one ``observation`` row per array slot
    (``id, target_id, ordinal, valid_from, valid_to``) and the optional physical
    ``governance`` row carrying review state for the same logical edge. A bundle
    is visible only once the source row's entity contribution exists, so a failed
    materialization batch never shows a partial graph. ``project``, ``tenant``
    and ``branch`` are SQL expressions for the scope; ``joins`` and ``bounds``
    are builder-owned SQL, never request values.

    Bundles are read per owner (``visible_rows_sql``): each arm seeks its own
    label in ``ix_tabular_relationship_bundle_outgoing`` or reads its own
    partial ``target_entity_ids`` index, where the owner ``OR`` read every
    branch's bundles of an entity and filtered them out. ``rows_branch`` is
    ``branch`` spelled so it stands inside that derived table (default
    ``branch``). ``rows`` replaces that owner selection with a builder-owned
    bundle relation, such as every namespace for governance workers.

    Each ``observation`` also carries its slot's ``access_tuple_id``; readers
    under row-level security see only slots ``bundled_observation_visible_sql``
    admits, so a bundled edge is exactly as visible as a physical one.
    """
    rows = rows or visible_rows_sql(
        "tabular_relationship_bundles",
        branch=rows_branch or branch,
        where=f"project_id={rows_project or project}",
    )
    return f"""
        FROM {rows} bundle {joins}
        JOIN tabular_ontology_mappings mapping ON mapping.id=bundle.mapping_id
          AND mapping.project_id={project}
          AND {tenant_check("mapping")}
        JOIN ontology_projection_runs projection
          ON projection.id=bundle.relationship_projection_run_id
          AND projection.project_id={project}
          AND {tenant_check("projection")}
          AND {
        same_scope_sql(
            "projection.project_branch_id",
            "bundle.project_branch_id",
            left_table="ontology_projection_runs",
            right_table="tabular_relationship_bundles",
        )
    }
        CROSS JOIN LATERAL unnest(bundle.relationship_ids,bundle.target_entity_ids,
            bundle.mapping_ordinals,bundle.valid_from_values,bundle.valid_to_values,
            bundle.access_tuple_ids)
          AS observation(id,target_id,ordinal,valid_from,valid_to,access_tuple_id)
        LEFT JOIN entity_relationships governance ON governance.id=observation.id
          AND governance.project_id={project}
          AND {tenant_check("governance")}
          AND ({main_owned_sql("governance", table="entity_relationships")}
               OR governance.project_branch_id={branch})
        WHERE bundle.project_id={project}
          AND {tenant_check("bundle")}
          AND {bundled_observation_visible_sql()}
          {bounds}
          AND {bundle_source_row_exists_sql("bundle", project=project, tenant=tenant)}
    """


def _canonical_observations_sql(candidates: str) -> str:
    """Apply branch visibility before bundled observations supersede physical rows."""
    overlay = branch_resource_overlay_predicate_sql(
        "candidate", resource_kind="relationship"
    ).replace(":current_project_branch_id", "scope.branch_id")
    return f"""{candidates}, visible AS (
        SELECT candidate.*,
               bool_or(candidate.bundled) OVER (PARTITION BY candidate.id) AS has_bundle
        FROM candidates candidate CROSS JOIN scope WHERE {overlay}
    ), observations AS (
        SELECT * FROM visible WHERE bundled OR NOT has_bundle
    )
    """


def network_relationships_sql(
    *,
    projection_scope: bool = False,
    bounded_ids: bool = False,
    selected_edges: bool = False,
    indexed_selection: bool = False,
    incident: bool = False,
    owner_side: bool = False,
) -> str:
    """Return the canonical logical-edge relation for projection readers.

    ``owner_side`` marks SQL rendered into a definer function (see
    ``selected_bundle_ids_sql``).
    """
    candidates = _relationship_candidates_sql(
        projection_scope=projection_scope,
        bounded_ids=bounded_ids,
        selected_edges=selected_edges,
        indexed_selection=indexed_selection,
        incident=incident,
        owner_side=owner_side,
    )
    return f"""{_canonical_observations_sql(candidates)}
    SELECT DISTINCT ON (id)
           id, count(*) OVER edge AS source_observation_count,
           min(created_at) OVER edge AS created_at, max(updated_at) OVER edge AS updated_at,
           tenant_id, project_id, project_branch_id, from_entity_id, to_entity_id,
           relationship_type, properties, confidence, review_status,
           source_asset_kind, source_asset_id,
           projection_run_id, projector_id, write_scope, source_materialization_id,
           source_locator, output_locator,
           CASE WHEN bool_or(valid_from IS NULL) OVER edge THEN NULL
                ELSE min(valid_from) OVER edge END AS valid_from,
           CASE WHEN bool_or(valid_to IS NULL) OVER edge THEN NULL
                ELSE max(valid_to) OVER edge END AS valid_to
    FROM observations
    WINDOW edge AS (PARTITION BY id)
    ORDER BY id, project_branch_id NULLS LAST, updated_at DESC,
             from_entity_id, to_entity_id, relationship_type, observation_key
    """


def network_relationship_projection_sql() -> str:
    """Topology and governance inputs with the canonical representative choice.

    Bundled observations are source-backed: the full reader strips their
    inference marker too. Physical markers still pass through the shared
    corroboration rule when the projection classifies the selected edge.
    """
    candidates = _relationship_candidates_sql(projection_only=True)
    return f"""{_canonical_observations_sql(candidates)}
    SELECT DISTINCT ON (id)
           id, max(updated_at) OVER (PARTITION BY id) AS updated_at,
           tenant_id, project_id, project_branch_id, from_entity_id, to_entity_id,
           relationship_type, properties, review_status
    FROM observations
    ORDER BY id, project_branch_id NULLS LAST, updated_at DESC,
             from_entity_id, to_entity_id, relationship_type, observation_key
    """


def network_relationship_bounds_sql() -> str:
    """Aggregate temporal hulls for the indexed full-export selection.

    Apply the canonical overlay before deciding whether bundles supersede physical
    rows. Each bound is independently unbounded if any retained observation lacks
    it. No representative metadata or observation ordering affects this result.
    """
    candidates = _relationship_candidates_sql(
        projection_scope=True, selected_edges=True, indexed_selection=True, bounds_only=True
    )
    overlay = branch_resource_overlay_predicate_sql(
        "candidate", resource_kind="relationship"
    ).replace(":current_project_branch_id", "scope.branch_id")
    return f"""{candidates}, grouped AS (
        SELECT id, bool_or(bundled) AS has_bundle,
               bool_or(valid_from IS NULL) AS from_unbounded,
               bool_or(valid_to IS NULL) AS to_unbounded,
               min(valid_from) AS from_bound, max(valid_to) AS to_bound,
               bool_or(valid_from IS NULL) FILTER (WHERE bundled) AS bundle_from_unbounded,
               bool_or(valid_to IS NULL) FILTER (WHERE bundled) AS bundle_to_unbounded,
               min(valid_from) FILTER (WHERE bundled) AS bundle_from_bound,
               max(valid_to) FILTER (WHERE bundled) AS bundle_to_bound
        FROM candidates candidate CROSS JOIN scope WHERE {overlay}
        GROUP BY id
    )
    SELECT id,
           CASE WHEN has_bundle THEN
               CASE WHEN bundle_from_unbounded THEN NULL ELSE bundle_from_bound END
               ELSE CASE WHEN from_unbounded THEN NULL ELSE from_bound END END AS valid_from,
           CASE WHEN has_bundle THEN
               CASE WHEN bundle_to_unbounded THEN NULL ELSE bundle_to_bound END
               ELSE CASE WHEN to_unbounded THEN NULL ELSE to_bound END END AS valid_to
    FROM grouped
    """


def network_relationship_signature_sql() -> str:
    """Aggregate canonical evidence without sorting representative edge metadata.

    Visible bundles supersede physical observations of the same relationship.
    Count every retained observation, including repeated evidence, before counting
    logical edges. This preserves the full reader's freshness tuple exactly.
    """
    candidates = _relationship_candidates_sql(signature_only=True)
    overlay = branch_resource_overlay_predicate_sql("candidate", resource_kind="relationship")
    return f"""{candidates}, grouped AS (
        SELECT id, count(*) FILTER (WHERE bundled) AS bundle_count,
               max(updated_at) FILTER (WHERE bundled) AS bundle_updated,
               count(*) AS total_count, max(updated_at) AS total_updated
        FROM candidates candidate WHERE {overlay}
        GROUP BY id
    )
    SELECT count(*)::bigint,
           max(CASE WHEN bundle_count > 0 THEN bundle_updated ELSE total_updated END),
           coalesce(sum(CASE WHEN bundle_count > 0 THEN bundle_count ELSE total_count END), 0)
    FROM grouped
    """


__all__ = [
    "NETWORK_RELATIONSHIP_CONTRACT",
    "bundle_source_row_exists_sql",
    "bundled_observation_visible_sql",
    "SELECTED_EDGE_BOUNDS_RELATION",
    "SELECTED_EDGES_RELATION",
    "bundled_relationship_observations_sql",
    "selected_bundle_ids_sql",
    "network_relationships_sql",
    "network_relationship_projection_sql",
    "network_relationship_bounds_sql",
    "network_relationship_signature_sql",
]


def with_selected_relationship_bounds_sql(
    edge_selection: str,
    *,
    order_by: str = "selected.lod_rank, selected.relationship_id",
) -> str:
    """Attach bounds after a caller-owned SQL selection has bounded the edge set.

    Both arguments are static SQL from internal query builders, never request values.
    Materializing the selection prevents a window read from expanding unrelated bundles.
    """
    relationships = network_relationships_sql(projection_scope=True, selected_edges=True)
    return f"""
        WITH {SELECTED_EDGES_RELATION} AS MATERIALIZED ({edge_selection})
        SELECT selected.*, rel.valid_from, rel.valid_to
        FROM {SELECTED_EDGES_RELATION} selected
        LEFT JOIN ({relationships}) rel ON rel.id=selected.relationship_id
        ORDER BY {order_by}
    """
