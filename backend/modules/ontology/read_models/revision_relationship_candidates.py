"""Logical relationship candidates shared by the canonical read-model queries.

A relationship is one logical edge whether it is stored as an
``entity_relationships`` row or observed by ``tabular_relationship_bundles``
rows (a bundled mapping writes no physical row at all). Every canonical query
selects its candidates from both shapes here, applies the same scope, operation,
review, type and valid-time predicates to each, then resolves endpoints through
the active revision. A physical row wins over bundled observations of the same
relationship id, and repeated observations of one edge collapse to one row.
"""

from __future__ import annotations

from typing import NamedTuple

from backend.core.ontology.branch_scope_sql import unreplaced_by_branch_sql
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql
from backend.core.ontology.logical_relationships import (
    bundled_relationship_observations_sql,
)
from backend.modules.assets.types import AssetKind
from backend.modules.ontology.property_filters import (
    PROJECT_ENTITY_IDS_SQL,
    PROJECT_RELATIONSHIP_IDS_SQL,
)
from backend.modules.ontology.read_models.branch_entity_identity import canonical_branch_entity_sql
from backend.modules.ontology.read_models.foreign_endpoints_sql import (
    ENDPOINT_PROJECT_COLUMNS,
    FOREIGN_PROJECTS_CTE,
    FOREIGN_REVISIONS_CTE,
    SOURCE_ENDPOINT_DENIALS_CTES,
    foreign_canonical_join_sql,
    in_linked_projects,
    live_or_tombstoned_foreign,
    same_project_endpoints_only,
    source_project_endpoints_only,
)
from backend.modules.ontology.read_models.relationship_type_filter import (
    SINGLE_TYPE,
    RelationshipTypeFilter,
)
from backend.modules.ontology.read_models.revision_sql import (
    RELATIONSHIP_TEST_SCOPE_SQL,
    RELATIONSHIP_VALID_AT_SQL,
    SOURCE_ENTITY_TEST_SCOPE_SQL,
    TARGET_ENTITY_TEST_SCOPE_SQL,
)
from backend.modules.permissions.data_access.operation_gate import operation_admitted_sql
from backend.modules.permissions.data_access.rules import AccessOperation
from backend.modules.permissions.disclosure import public_source_projects

#: Relation the per-entity queries expose: ``(requested_id, entity_id)`` for
#: every requested entity and each member merged into its canonical entity.
ENTITY_MEMBERS_RELATION = "entity_members"


class _OperationGuards(NamedTuple):
    relationship: str
    source: str
    target: str
    params: dict[str, object]
    #: CTEs the endpoint predicates read; empty unless a public read has sources.
    ctes: str


def _operation_guards(operation: AccessOperation) -> _OperationGuards:
    """Relationship, source and target predicates for a non-read ``operation``.

    Row-level security already withholds unreadable edges and endpoints. Each
    predicate evaluates its denial set once per statement. A public read of an
    app with live source projects also admits an endpoint in one of them, gated
    by that project's own denials (the returned CTEs); any other foreign endpoint
    still excludes its edge.
    """

    relationship, relationship_params = operation_admitted_sql(
        kind=AssetKind.RELATIONSHIP,
        id_sql="r.id",
        candidate_ids_sql=PROJECT_RELATIONSHIP_IDS_SQL,
        operation=operation,
        prefix="relationship_operation",
    )
    source, endpoint_params = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="source_entity.id",
        candidate_ids_sql=PROJECT_ENTITY_IDS_SQL,
        operation=operation,
        prefix="endpoint_operation",
    )
    target, _ = operation_admitted_sql(
        kind=AssetKind.ENTITY,
        id_sql="target_entity.id",
        candidate_ids_sql=PROJECT_ENTITY_IDS_SQL,
        operation=operation,
        prefix="endpoint_operation",
    )
    params = {**relationship_params, **endpoint_params}
    sources = public_source_projects()
    if source == "TRUE" or not sources:
        source, target = same_project_endpoints_only(source, target)
        return _OperationGuards(relationship, source, target, params, "")
    source, target = source_project_endpoints_only(source, target)
    params["endpoint_source_projects"] = [str(project) for project in sources]
    return _OperationGuards(relationship, source, target, params, SOURCE_ENDPOINT_DENIALS_CTES)


def relationship_operation_params(operation: AccessOperation) -> dict[str, object]:
    """Bind parameters of :func:`canonical_relationship_ctes_sql` for ``operation``."""

    return _operation_guards(operation).params


def _tenant_check(alias: str) -> str:
    return f"((:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id)"


def _bundled_relation_sql(
    bounds: str, endpoint: str | None = None, types: RelationshipTypeFilter = SINGLE_TYPE
) -> str:
    """A derived relation shaped like ``entity_relationships`` for bundled edges."""

    # Resolve eligible mappings once, before expanding their observation arrays.
    # Filtering the joined mapping's slot below alone lets the planner probe
    # source contributions and governance for unrelated relationship types first.
    bounds += f"""
        AND ({types.absent} OR EXISTS (SELECT 1 FROM relationship_type_mappings))
        AND ({types.absent} OR bundle.mapping_id = ANY(ARRAY(
            SELECT id FROM relationship_type_mappings
        )))
    """
    if endpoint:
        # A bundle can hold years of unrelated observations. Reject bundles
        # with no matching slot before probing contribution and endpoint rows.
        # Keep the exact predicates below too: this is only a coarse prefilter.
        member_bound = (
            f"AND candidate.target_id = ANY(ARRAY(SELECT entity_id FROM {ENTITY_MEMBERS_RELATION}))"
            if endpoint == "to_entity_id"
            else ""
        )
        valid_predicate = RELATIONSHIP_VALID_AT_SQL.replace("r.", "candidate.")
        slot_type_matches = types.matches(
            "mapping.mapping_config->'relationship_mappings'->candidate.ordinal"
            "->>'relationship_type'"
        )
        bounds += f"""
            AND EXISTS (
                SELECT 1
                FROM unnest(bundle.target_entity_ids, bundle.mapping_ordinals,
                    bundle.valid_from_values, bundle.valid_to_values)
                    AS candidate(target_id, ordinal, valid_from, valid_to)
                WHERE {valid_predicate}
                  {member_bound}
                  AND ({types.absent} OR {slot_type_matches})
            )
        """
    source = bundled_relationship_observations_sql(
        project=":project_id",
        tenant=":tenant_id",
        branch=":current_project_branch_id",
        tenant_check=_tenant_check,
        bounds=bounds,
    )
    return f"""(
        SELECT observation.id,
               greatest(bundle.updated_at, mapping.updated_at, governance.updated_at)
                   AS updated_at,
               bundle.project_id, bundle.tenant_id, bundle.project_branch_id,
               bundle.source_entity_id AS from_entity_id,
               observation.target_id AS to_entity_id,
               mapping.mapping_config->'relationship_mappings'->observation.ordinal
                   ->>'relationship_type' AS relationship_type,
               coalesce(governance.review_status, 'accepted') AS review_status,
               observation.valid_from, observation.valid_to
        {source}
    )"""


_BUNDLE_MEMBER_BOUNDS = {
    "from_entity_id": (
        f"AND bundle.source_entity_id = ANY(ARRAY(SELECT entity_id FROM {ENTITY_MEMBERS_RELATION}))"
    ),
    "to_entity_id": (
        f"AND bundle.target_entity_ids && ARRAY(SELECT entity_id FROM {ENTITY_MEMBERS_RELATION})"
    ),
}


#: The overlay on a bundled edge. ``bundled_relationship_observations_sql``
#: already keeps only Main's and the current branch's bundles, so only the
#: replacement check is left: a branch hides the Main edges it replaced.
_BUNDLED_REPLACEMENT_SQL = unreplaced_by_branch_sql("r", resource_kind="relationship")


def _main_or_current_branch_entity(alias: str) -> str:
    branch = branch_owned_sql(alias, param="current_project_branch_id", table="entities")
    return f"({main_owned_sql(alias, table='entities')} OR {branch})"


def _endpoint_join_sql(expression: str, alias: str, *, bounded: bool) -> str:
    if not bounded:
        return f"JOIN entities {alias} ON {alias}.id = {expression}"
    # A member-bounded read already knows the candidate endpoint IDs. Keep
    # these as point lookups: flattening the join lets a merge join scan a
    # project's other branches before applying the Main membership predicate.
    # OFFSET 0 retains the parameterized lookup without limiting its result.
    return f"""JOIN LATERAL (
        SELECT endpoint_row.* FROM entities endpoint_row
        WHERE endpoint_row.id = {expression}
        OFFSET 0
    ) {alias} ON TRUE"""


#: Readable review states, one candidate arm each for stored edges. The
#: ``*_accepted`` endpoint indexes are partial on ``review_status = 'accepted'``,
#: so an ``IN`` over both states cannot use them and falls back to the plain
#: endpoint index (every edge of a hub entity). The states are disjoint and the
#: arms are combined with ``UNION``, so the candidate set is unchanged. Bundled
#: edges have no such index and keep one arm.
_BOTH_REVIEW_STATUSES = "r.review_status IN ('accepted', 'manual_asserted')"
_REVIEW_STATUS_ARMS: tuple[tuple[bool, str], ...] = (
    (False, "r.review_status = 'accepted'"),
    (False, "r.review_status = 'manual_asserted'"),
    (True, _BOTH_REVIEW_STATUSES),
)


def _candidate_arm_sql(
    *,
    bundled: bool,
    endpoint: str | None,
    per_requested_entity: bool,
    operation_predicate: str,
    types: RelationshipTypeFilter,
    review_status: str,
    owner_column: str = "project_id",
) -> str:
    """One UNION arm: physical or bundled edges touching the members at ``endpoint``.

    ``endpoint`` is ``None`` for a project-wide read with no member relation.
    The bundled relation is bounded by the members before unnesting so the
    outgoing btree and the incoming GIN index prune bundles first.

    ``owner_column`` names the column that must equal ``:project_id``: the
    edge's own project, or for an inbound arm the stamp of the member's side.
    """

    if bundled:
        relation = _bundled_relation_sql(
            _BUNDLE_MEMBER_BOUNDS[endpoint] if endpoint else "", endpoint, types
        )
    else:
        relation = "entity_relationships"
    # Bound stored edges before project-wide scope/marking joins, just as the
    # compact relation is bounded before unnesting. The member join still assigns
    # every edge to each requested entity whose component contains the endpoint.
    physical_bounds = (
        f"AND r.{endpoint} = ANY(ARRAY(SELECT entity_id FROM {ENTITY_MEMBERS_RELATION}))"
        if endpoint and not bundled
        else ""
    )
    requested_column = "member.requested_id, " if per_requested_entity else ""
    member_join = (
        f"JOIN {ENTITY_MEMBERS_RELATION} member ON member.entity_id = r.{endpoint}"
        if per_requested_entity
        else ""
    )
    return f"""
        SELECT {requested_column}r.id, r.updated_at, r.from_entity_id, r.to_entity_id,
               r.relationship_type,
               {str(bundled).lower()} AS bundled
        FROM {relation} r
        {member_join}
        {_endpoint_join_sql("r.from_entity_id", "raw_from_entity", bounded=endpoint is not None)}
        {_endpoint_join_sql("r.to_entity_id", "raw_to_entity", bounded=endpoint is not None)}
        WHERE r.{owner_column} = :project_id
          {physical_bounds}
          AND {_tenant_check("r")}
          AND {in_linked_projects("raw_from_entity.project_id")}
          AND {in_linked_projects("raw_to_entity.project_id")}
          AND {_tenant_check("raw_from_entity")}
          AND {_tenant_check("raw_to_entity")}
          AND {review_status}
          AND ({types.absent} OR {types.matches("r.relationship_type")})
          AND {RELATIONSHIP_VALID_AT_SQL}
          AND {_BUNDLED_REPLACEMENT_SQL if bundled else RELATIONSHIP_TEST_SCOPE_SQL}
          AND {_main_or_current_branch_entity("raw_from_entity")}
          AND {_main_or_current_branch_entity("raw_to_entity")}
          AND {operation_predicate}
    """


def canonical_relationship_ctes_sql(
    *,
    per_requested_entity: bool,
    operation: AccessOperation = "read",
    candidate_endpoint: str | None = None,
    eligible_joins: str = "",
    eligible_predicate: str = "",
    types: RelationshipTypeFilter = SINGLE_TYPE,
    membership_map: bool = False,
) -> str:
    """CTEs ``candidate_relationships``, ``canonical_relationships``, ``eligible_relationships``.

    With ``per_requested_entity`` the caller defines ``entity_members`` and every
    row carries ``requested_id``. A set-bounded caller may instead supply
    ``candidate_endpoint`` and an ``entity_members(entity_id)`` relation; the
    physical and bundled candidate arms then use their endpoint indexes before
    canonicalization. ``candidate_endpoint="both"`` reads the edges at either
    endpoint of the members in one statement. Otherwise the candidates span the
    project.
    ``eligible_relationships`` exposes ``relationship_id``, ``updated_at`` and
    the canonical endpoints (plus ``requested_id``), restricted to distinct,
    visible, unarchived endpoint entities, narrowed by the builder-owned
    ``eligible_joins`` / ``eligible_predicate`` SQL. Row-level security decides
    which edges and endpoints the caller reads; a non-read ``operation`` (or a
    public read) also excludes edges and endpoints denied for it.

    ``types`` chooses between the single ``:relationship_type`` filter and the
    ``:relationship_types`` allowlist.

    ``membership_map`` reads the per-entity endpoint identities from an
    ``effective_membership_map`` the caller defines
    (``branch_entity_identity.effective_membership_map_cte``).

    Binds: ``project_id``, ``tenant_id``, ``relationship_type`` (or
    ``relationship_types``), ``valid_at``,
    ``valid_from``, ``valid_to``,
    ``current_project_branch_id`` and :func:`relationship_operation_params`.
    """

    if candidate_endpoint not in (None, "from_entity_id", "to_entity_id", "both"):
        raise ValueError("candidate_endpoint must name a relationship endpoint")
    if per_requested_entity and candidate_endpoint is not None:
        raise ValueError("candidate_endpoint is only valid for set-bounded reads")
    endpoints: tuple[str | None, ...]
    if per_requested_entity or candidate_endpoint == "both":
        endpoints = ("from_entity_id", "to_entity_id")
    else:
        endpoints = (candidate_endpoint,)
    guards = _operation_guards(operation)
    arms = [
        _candidate_arm_sql(
            bundled=bundled,
            endpoint=endpoint,
            per_requested_entity=per_requested_entity,
            operation_predicate=guards.relationship,
            types=types,
            review_status=review_status,
        )
        for bundled, review_status in _REVIEW_STATUS_ARMS
        for endpoint in endpoints
    ]
    # Other projects' edges into a member: their stamp for the member's side
    # names this project, which the (stamp, endpoint) partial indexes find
    # directly. Bundles never carry another project's target (a mapping with
    # ``target_project_id`` writes physical rows), so these arms are physical.
    # Only a read with no restriction beyond row-level security takes them: a
    # non-read operation's denial probes list this project's relationships and
    # entities, so an edge stored elsewhere would skip its restrictions there.
    unrestricted_read = guards.relationship == "TRUE" and guards.source == "TRUE"
    if unrestricted_read:
        arms += [
            _candidate_arm_sql(
                bundled=False,
                endpoint=endpoint,
                per_requested_entity=per_requested_entity,
                operation_predicate=guards.relationship,
                types=types,
                review_status=_BOTH_REVIEW_STATUSES,
                owner_column=ENDPOINT_PROJECT_COLUMNS[endpoint],
            )
            for endpoint in endpoints
            if endpoint is not None  # a project-wide read has no member endpoint
        ]
    requested = "r.requested_id, " if per_requested_entity else ""
    identity_joins, _, canonical_id = canonical_branch_entity_sql(
        "endpoint.entity_id",
        "endpoint_identity",
        project_branch_id_sql="endpoint_entity.project_branch_id",
    )
    identity_ctes = f"""
        endpoint_ids AS (
            SELECT from_entity_id AS entity_id FROM candidate_relationships
            UNION
            SELECT to_entity_id AS entity_id FROM candidate_relationships
        ),
        endpoint_identities AS MATERIALIZED (
            SELECT endpoint.entity_id, {canonical_id} AS canonical_entity_id
            FROM endpoint_ids endpoint
            JOIN entities endpoint_entity ON endpoint_entity.id = endpoint.entity_id
            {identity_joins}
        ),
        identity_map AS MATERIALIZED (
            SELECT jsonb_object_agg(entity_id, canonical_entity_id) AS canonical_of
            FROM endpoint_identities
        ),
    """
    # Each edge looks its two endpoints up by key. Joining the identities instead
    # leaves the cost to the planner's row estimate, which row-level security
    # makes far too low: it then compares every edge with every endpoint.
    from_id = "(identity_map.canonical_of ->> r.from_entity_id::text)::uuid"
    to_id = "(identity_map.canonical_of ->> r.to_entity_id::text)::uuid"
    readable_endpoints = f"WHERE {from_id} IS NOT NULL AND {to_id} IS NOT NULL"
    from_joins = "CROSS JOIN identity_map"
    to_joins = ""
    if per_requested_entity:
        # Bounded member reads retain their parameterized endpoint lookups.
        # Materializing their candidate set defeats the bounded planner path.
        identity_ctes = ""
        readable_endpoints = ""
        from_joins, _, from_id = canonical_branch_entity_sql(
            "r.from_entity_id", "from_identity", membership_map=membership_map
        )
        to_joins, _, to_id = canonical_branch_entity_sql(
            "r.to_entity_id", "to_identity", membership_map=membership_map
        )
    # An endpoint of another project resolves through that project's Main
    # membership (rule 6), found by one probe of the persisted effective set.
    from_joins += foreign_canonical_join_sql("r.from_entity_id", "foreign_from")
    to_joins += foreign_canonical_join_sql("r.to_entity_id", "foreign_to")
    from_id = f"COALESCE(foreign_from.canonical_entity_id, {from_id})"
    to_id = f"COALESCE(foreign_to.canonical_entity_id, {to_id})"
    bounded = per_requested_entity or candidate_endpoint is not None
    source_join = _endpoint_join_sql(
        "cr.canonical_from_entity_id", "source_entity", bounded=bounded
    )
    target_join = _endpoint_join_sql("cr.canonical_to_entity_id", "target_entity", bounded=bounded)
    # Stored endpoints may refer to replaced Main rows. Keep those candidates;
    # the canonical stage translates them to branch copies and the eligible
    # stage enforces visibility, archive status and operation requirements on those
    # effective endpoints. Relationship-level replacement remains enforced above.
    return f"""
        {FOREIGN_PROJECTS_CTE},
        {FOREIGN_REVISIONS_CTE},
        relationship_type_mappings AS MATERIALIZED (
            SELECT type_mapping.id FROM tabular_ontology_mappings type_mapping
            WHERE {types.present}
              AND type_mapping.project_id = :project_id
              AND {_tenant_check("type_mapping")}
              AND EXISTS (
                  SELECT 1 FROM jsonb_array_elements(
                      type_mapping.mapping_config::jsonb->'relationship_mappings'
                  ) configured_relationship
                  WHERE {types.matches("configured_relationship->>'relationship_type'")}
              )
              -- Coarse index-only existence gate; the bundle arm below still
              -- enforces tenant, project, branch and observation visibility.
              AND EXISTS (
                  SELECT 1 FROM tabular_relationship_bundles mapped_bundle
                  WHERE mapped_bundle.mapping_id = type_mapping.id
                  LIMIT 1
                  OFFSET 0
              )
        ),
        candidate_relationships AS (
            {" UNION ".join(arms)}
        ),
        {identity_ctes}
        canonical_relationships AS (
            SELECT DISTINCT ON ({requested}r.id)
                {requested}
                r.id AS relationship_id,
                r.updated_at,
                r.relationship_type,
                {from_id} AS canonical_from_entity_id,
                {to_id} AS canonical_to_entity_id
            FROM candidate_relationships r
            {from_joins}
            {to_joins}
            {readable_endpoints}
            ORDER BY {requested}r.id, r.bundled, r.updated_at DESC NULLS LAST
        ),{guards.ctes}
        eligible_relationships AS (
            SELECT cr.*
            FROM canonical_relationships cr
            {eligible_joins}
            {source_join}
            {target_join}
            WHERE cr.canonical_from_entity_id != cr.canonical_to_entity_id
              AND {in_linked_projects("source_entity.project_id")}
              AND {in_linked_projects("target_entity.project_id")}
              AND {_tenant_check("source_entity")}
              AND {_tenant_check("target_entity")}
              AND {live_or_tombstoned_foreign("source_entity")}
              AND {live_or_tombstoned_foreign("target_entity")}
              AND {SOURCE_ENTITY_TEST_SCOPE_SQL}
              AND {TARGET_ENTITY_TEST_SCOPE_SQL}
              AND {guards.source}
              AND {guards.target}
              {eligible_predicate}
        )
    """


__all__ = [
    "ENTITY_MEMBERS_RELATION",
    "canonical_relationship_ctes_sql",
    "relationship_operation_params",
]
