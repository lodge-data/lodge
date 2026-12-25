"""Resolve graph identities to their visible branch copies inside bounded SQL reads."""

import re


def canonical_branch_entity_sql(
    entity_sql: str,
    prefix: str,
    *,
    project_branch_id_sql: str | None = None,
    membership_map: bool = False,
) -> tuple[str, str, str]:
    """Return joins, graph ID and visible ID for a builder-owned entity expression.

    A graph membership can name a Main entity while its branch copy has a new
    physical ID. Prefer explicit membership of the requested physical entity,
    then membership of its branch copy or logical identity, and finally select
    the branch copy of that canonical identity. Endpoint visibility is checked
    by the caller. When the caller already has the entity's branch marker, it
    avoids the mutually exclusive negative copy lookup.

    The membership lookups are parameterized laterals by default: against a
    certified revision each one is a single probe of the persisted effective
    set's index. ``membership_map`` reads them from the statement's
    ``effective_membership_map`` instead (``effective_membership_map_cte``), a
    keyed lookup per row. Without that, a revision that fell back to the delta
    walk rescans the walk's whole output for every row and every lookup
    (measured: 30,921 edges x 4,000 memberships, 9.8 s).
    """
    if not re.fullmatch(r"[a-z][a-z0-9_]*", prefix):
        raise ValueError("Invalid SQL alias prefix")
    if project_branch_id_sql is not None and not re.fullmatch(
        r"[a-z][a-z0-9_]*\.[a-z][a-z0-9_]*", project_branch_id_sql
    ):
        raise ValueError("Invalid project branch ID SQL expression")

    def copy_join(alias: str, predicate: str) -> str:
        # Preserve the parameterized lookup: flattening this join lets bad
        # membership cardinality estimates scan the complete branch ledger.
        # OFFSET 0 is a planner boundary, not a row limit.
        return f"""LEFT JOIN LATERAL (
            SELECT {alias}.resource_id, {alias}.logical_resource_id
            FROM project_branch_changes {alias}
            WHERE {alias}.branch_id = :current_project_branch_id
           AND {alias}.project_id = :project_id
           -- Tenantless ledger rows are valid legacy project-owned state.
           AND ({alias}.tenant_id IS NULL OR {alias}.tenant_id = :tenant_id)
           AND {alias}.resource_kind = 'entity'
           AND {predicate}
            OFFSET 0
        ) {alias} ON TRUE"""

    original = f"{prefix}_original"
    requested_copy = f"{prefix}_requested_copy"
    copied = f"{prefix}_copied"
    direct = f"{prefix}_direct"
    logical = f"{prefix}_logical"
    visible = f"{prefix}_visible"
    logical_id = f"COALESCE({original}.logical_resource_id, {entity_sql})"
    original_predicate = f"{original}.resource_id = {entity_sql}"
    if project_branch_id_sql is not None:
        original_predicate += f" AND {project_branch_id_sql} IS NOT NULL"
    requested_copy_predicate = (
        f"{requested_copy}.logical_resource_id = {logical_id} "
        f"AND {original}.logical_resource_id IS NULL"
    )
    if project_branch_id_sql is not None:
        requested_copy_predicate += f" AND {project_branch_id_sql} IS NULL"
    copied_condition = f"{requested_copy}.resource_id != {entity_sql}"
    logical_condition = (
        f"{original}.logical_resource_id IS NOT NULL"
        f" AND {original}.logical_resource_id != {entity_sql}"
    )
    if membership_map:
        # The map is an uncorrelated scalar subquery: PostgreSQL evaluates it once
        # per statement (an InitPlan) and each row pays one keyed read of it. ``->>``
        # is strict, so a NULL member (no branch copy, on Main) costs nothing, and an
        # absent member yields NULL exactly as an empty lateral does.
        members = "(SELECT members FROM effective_membership_map)"

        def mapped(member_sql: str) -> str:
            return f"CAST({members} ->> CAST({member_sql} AS text) AS uuid)"

        graph_id = (
            f"COALESCE({mapped(entity_sql)}, "
            f"CASE WHEN {copied_condition} THEN {mapped(f'{requested_copy}.resource_id')} END, "
            f"CASE WHEN {logical_condition} THEN {mapped(logical_id)} END, "
            f"{logical_id})"
        )
        joins = f"""
        {copy_join(original, original_predicate)}
        {copy_join(requested_copy, requested_copy_predicate)}
        {copy_join(visible, f"{visible}.logical_resource_id = {graph_id}")}
    """
        return joins, graph_id, f"COALESCE({visible}.resource_id, {graph_id})"
    graph_id = (
        f"COALESCE({direct}.canonical_entity_id, {copied}.canonical_entity_id, "
        f"{logical}.canonical_entity_id, {logical_id})"
    )
    joins = f"""
        {copy_join(original, original_predicate)}
        {copy_join(requested_copy, requested_copy_predicate)}
        LEFT JOIN LATERAL (
          SELECT canonical_entity_id FROM effective_revision_memberships
          WHERE member_entity_id = {entity_sql}
          OFFSET 0
        ) {direct} ON TRUE
        LEFT JOIN LATERAL (
          SELECT canonical_entity_id FROM effective_revision_memberships
          WHERE member_entity_id = {requested_copy}.resource_id
            AND {copied_condition}
          OFFSET 0
        ) {copied} ON TRUE
        LEFT JOIN LATERAL (
          SELECT canonical_entity_id FROM effective_revision_memberships
          WHERE member_entity_id = {logical_id}
         AND {logical_condition}
          OFFSET 0
        ) {logical} ON TRUE
        {copy_join(visible, f"{visible}.logical_resource_id = {graph_id}")}
    """
    return joins, graph_id, f"COALESCE({visible}.resource_id, {graph_id})"


def effective_membership_map_cte() -> str:
    """CTE ``effective_membership_map``: the effective memberships as one keyed object.

    ``members`` maps each member entity id to its canonical entity id, built once
    from ``effective_revision_memberships`` (one row per member). A
    ``canonical_branch_entity_sql(..., membership_map=True)`` lookup is then a
    keyed read of one in-memory value per row, whatever join the planner picks.
    """
    return """effective_membership_map AS MATERIALIZED (
            SELECT coalesce(
                jsonb_object_agg(
                    CAST(member_entity_id AS text), CAST(canonical_entity_id AS text)
                ),
                '{}'::jsonb
            ) AS members
            FROM effective_revision_memberships
        )"""
