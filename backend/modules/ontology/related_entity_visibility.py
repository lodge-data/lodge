"""Relationship-filtered entity pages using the shared canonical read model."""

from __future__ import annotations

import re
import uuid
from dataclasses import replace
from datetime import datetime
from typing import Literal, Sequence

from backend.modules.ontology.entity_visibility import EntityVisibility, entity_visibility
from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)
from backend.modules.ontology.property_filters import PropertyFilter
from backend.modules.ontology.read_models.revision_relationship_candidates import (
    ENTITY_MEMBERS_RELATION,
    canonical_relationship_ctes_sql,
    relationship_operation_params,
)


def related_entity_visibility(
    visibility: EntityVisibility,
    *,
    relationship_type: str,
    direction: Literal["outgoing", "incoming"],
    related_entity_type: str | None = None,
    related_entity_ids: Sequence[uuid.UUID] | None = None,
    related_property_filters: Sequence[PropertyFilter] = (),
    valid_at: datetime | None = None,
    valid_from: datetime | None = None,
    valid_to: datetime | None = None,
) -> EntityVisibility:
    """Restrict a page to entities with a readable matching relationship.

    `outgoing` lists sources; `incoming` lists targets. The opposite endpoint
    is filtered through the ordinary entity visibility/property rules, under the
    same operation as ``visibility``. Row-level security hides unreadable edges
    and endpoints, so a hidden relationship or endpoint cannot make an entity
    appear in a page or total.
    All filtering happens before pagination; no bounded edge window or client
    side scan is used as a proxy for a complete relationship query.
    """
    if direction not in ("outgoing", "incoming"):
        raise ValueError("relationship direction must be outgoing or incoming")
    if not relationship_type or len(relationship_type) > 200:
        raise ValueError("relationship type must contain 1 to 200 characters")
    if any(
        value is not None and value.utcoffset() is None
        for value in (valid_at, valid_from, valid_to)
    ):
        raise ValueError("Relationship dates must include a timezone")
    if valid_from is not None and valid_to is not None and valid_from > valid_to:
        raise ValueError("Relationship valid_from must not be after valid_to")
    related = entity_visibility(
        visibility.session,
        project_id=visibility.params["project_id"],
        tenant_id=visibility.params["tenant_id"],
        entity_type=related_entity_type,
        entity_ids=related_entity_ids,
        property_filters=related_property_filters,
        correlated_property_filters=True,
        operation=visibility.operation,
        _cte_prefix="related_",
    )
    # The two entity filters may use the same property indexes but different
    # values. Namespace bind names, not values or builder-owned table aliases.
    related_where = re.sub(
        r"(?<!:):([a-z_][a-z0-9_]*)",
        lambda match: ":related_" + match.group(1),
        related.where_clause,
    )
    params = {
        **visibility.params,
        **{"related_" + key: value for key, value in related.params.items()},
        "relationship_type": relationship_type,
        "valid_at": valid_at,
        "valid_from": valid_from,
        "valid_to": valid_to,
        **relationship_operation_params(visibility.operation),
    }
    guards = []
    selected = "canonical_from_entity_id" if direction == "outgoing" else "canonical_to_entity_id"
    opposite = "canonical_to_entity_id" if direction == "outgoing" else "canonical_from_entity_id"
    selected_endpoint = "from_entity_id" if direction == "outgoing" else "to_entity_id"
    opposite_endpoint = "to_entity_id" if direction == "outgoing" else "from_entity_id"
    # Keep this as a membership expression so PostgreSQL can hash the related
    # IDs once instead of comparing every edge with every related entity.
    guards.append(f"AND (cr.{opposite} IN (SELECT id FROM related_visible_entities)) IS TRUE")
    eligible_predicate = "\n".join(guards)

    def candidates_sql(endpoint: str) -> str:
        return canonical_relationship_ctes_sql(
            per_requested_entity=False,
            operation=visibility.operation,
            candidate_endpoint=endpoint,
            eligible_predicate=eligible_predicate,
        )

    related_ctes = related.with_clause.removeprefix("WITH RECURSIVE\n").removeprefix("WITH\n")
    related_ctes = re.sub(
        r"(?<!:):([a-z_][a-z0-9_]*)",
        lambda match: ":related_" + match.group(1),
        related_ctes,
    )
    if related_ctes:
        related_ctes += ","
    related_membership_name = (
        "related_effective_revision_memberships"
        if "related_effective_revision_memberships" in related_ctes
        else "effective_revision_memberships"
    )
    base_ctes = visibility.with_clause.removeprefix("WITH RECURSIVE\n").removeprefix("WITH\n")
    if "effective_revision_memberships" not in base_ctes:
        base_ctes = (
            effective_revision_membership_cte(include_self_overrides=True, inline=True)
            + ("," if base_ctes else "")
            + base_ctes
        )
    if base_ctes:
        base_ctes += ","
    directory_join = (
        " JOIN related_directory_members directory_member"
        " ON directory_member.entity_id = entity_row.id"
    )

    def with_clause(
        members_ctes: str,
        candidates: str,
        *,
        related_filter: str = "",
        directory_filter: str = "",
    ) -> str:
        return f"""WITH RECURSIVE
            {base_ctes}
            {related_ctes}
            related_visible_entities AS MATERIALIZED (
                SELECT entity_row.id {related.from_clause} {related_where} {related_filter}
            ),
            {members_ctes},
            {candidates},
            related_directory_members AS MATERIALIZED (
                SELECT DISTINCT {selected} AS entity_id FROM eligible_relationships
                {directory_filter}
            )
        """

    # The edges are found from the related side: every entity that can be on
    # the other end, whoever it is related to.
    full_with_clause = with_clause(
        entity_members_ctes(
            ids_relation="related_visible_entities",
            prefix="related_",
            membership_name=related_membership_name,
        ),
        candidates_sql(opposite_endpoint),
    )
    # The same page restricted to a chunk of entities bound as
    # ``:source_chunk_ids``: the edges are found from the page's own side, so a
    # chunk of a large directory reads only its own entities' edges, never every
    # edge of the related cohort.
    chunk_with_clause = with_clause(
        f"""source_chunk AS MATERIALIZED (
                SELECT DISTINCT chunk.id FROM unnest(CAST(:source_chunk_ids AS uuid[])) AS chunk(id)
            ),
            {
            entity_members_ctes(
                ids_relation="source_chunk",
                prefix="source_",
                membership_name="effective_revision_memberships",
            )
        }""",
        candidates_sql(selected_endpoint),
        # Only the entities on the other end of the chunk's own edges can matter,
        # so the related entities' guards run for those, not for the cohort.
        related_filter=(
            f"AND entity_row.id = ANY(ARRAY(SELECT {opposite} FROM canonical_relationships))"
        ),
        # A member merged into or copied from a chunk entity names that entity.
        directory_filter=f"WHERE {selected} IN (SELECT id FROM source_chunk)",
    )
    cohort_probe_sql = f"""WITH RECURSIVE
            {base_ctes}
            {related_ctes}
            related_visible_entities AS MATERIALIZED (
                SELECT entity_row.id {related.from_clause} {related_where}
                LIMIT :related_cohort_probe
            )
        SELECT count(*) FROM related_visible_entities"""
    full = replace(
        visibility,
        selective=True,
        with_clause=full_with_clause,
        from_clause=visibility.from_clause + directory_join,
        table_from_clause=(
            visibility.table_from_clause + directory_join if visibility.table_from_clause else ""
        ),
        params=params,
    )
    return replace(full, chunk_with_clause=chunk_with_clause, cohort_probe_sql=cohort_probe_sql)


def entity_members_ctes(*, ids_relation: str, prefix: str, membership_name: str) -> str:
    """CTEs ending in ``entity_members``: ``ids_relation(id)`` and everything merged into them.

    The ids are canonical entities. Their members are the entities merged into
    them by the active revision, plus every selected-branch copy of any of
    those, which is what the stored relationship endpoints may name.
    """

    return f"""{prefix}identity_seeds AS MATERIALIZED (
                SELECT id AS entity_id FROM {ids_relation}
                UNION
                SELECT copy.logical_resource_id
                FROM {ids_relation} seed
                JOIN project_branch_changes copy ON copy.resource_id = seed.id
                WHERE copy.branch_id = :current_project_branch_id
                  AND copy.project_id = :project_id
                  AND (copy.tenant_id IS NULL OR copy.tenant_id = :tenant_id)
                  AND copy.resource_kind = 'entity'
            ),
            {prefix}graph_members AS MATERIALIZED (
                SELECT entity_id FROM {prefix}identity_seeds
                UNION
                -- An array condition, not a join: PostgreSQL sizes a join with the
                -- seeds as most of the membership table and scans all of it, where
                -- the array is an index condition on (revision, canonical entity).
                SELECT membership.member_entity_id
                FROM {membership_name} membership
                WHERE membership.canonical_entity_id
                    = ANY(ARRAY(SELECT entity_id FROM {prefix}identity_seeds))
            ),
            {ENTITY_MEMBERS_RELATION} AS MATERIALIZED (
                SELECT entity_id FROM {prefix}graph_members
                UNION
                -- Preserve one indexed overlay lookup per graph member. Flattening
                -- this join makes PostgreSQL scan the complete branch entity ledger.
                SELECT copy.resource_id
                FROM {prefix}graph_members member
                JOIN LATERAL (
                    SELECT branch_copy.resource_id
                    FROM project_branch_changes branch_copy
                    WHERE branch_copy.logical_resource_id = member.entity_id
                      AND branch_copy.branch_id = :current_project_branch_id
                      AND branch_copy.project_id = :project_id
                      AND (branch_copy.tenant_id IS NULL OR branch_copy.tenant_id = :tenant_id)
                      AND branch_copy.resource_kind = 'entity'
                    OFFSET 0
                ) copy ON TRUE
            )"""
