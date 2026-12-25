"""SQL snippets for resolving effective entity graph revision memberships."""

from __future__ import annotations

import re

_SQL_IDENTIFIER_RE = re.compile(r"^[a-z][a-z0-9_]*$")


def effective_revision_membership_cte(
    *,
    revision_param: str = "active_revision_id",
    chain_name: str = "revision_chain",
    membership_name: str = "effective_revision_memberships",
    include_self_overrides: bool = False,
    inline: bool = False,
    materialized: bool = False,
    member_entity_filter_sql: str | None = None,
    output_member_entity_ids_param: str | None = None,
) -> str:
    """Return CTEs for latest canonical overrides along a revision parent chain.

    Membership rows are revision deltas. The effective graph for a revision is
    the latest membership row for each member entity while walking from the
    active revision through its parents.

    FAST PATH. Activation persists the walk's full answer into
    ``entity_graph_effective_memberships`` (see ``revision_effective_store``),
    and when the queried revision has a completion certificate the emitted SQL answers
    from them with one indexed select: the recursive seed carries a
    ``NOT EXISTS`` guard, so the walk contributes zero rows and the persisted
    branch of the final UNION ALL contributes everything.

    DELTA SCAN. The queried revision's own deltas are read with
    ``revision_id = :revision``, which the planner sizes from statistics.
    Its ancestors' deltas are a second arm behind a one-time "the chain has
    ancestors" check. One scan filtered by an id array computed at run time
    cannot be sized, so the planner assumed most of the table matched and
    sequentially scanned every project's deltas: seconds per statement for a
    single-revision chain with no deltas at all. The completion guard sits
    above both arms, so a certified revision scans neither.
    A revision with no completion certificate — a draft mid-resolution, a
    checkpoint parent, or an active revision from before the backfill — falls
    through to the walk unchanged. The walk only steps to a lower
    ``revision_number`` (every parent is numbered below its child), so a
    parent cycle written by a bug ends the walk instead of looping forever.
    Any direct write to a revision's membership deltas deletes its persisted
    rows and completion certificate, so the guard is also the staleness gate.

    NO REVISION. A NULL revision matches nothing, but the ancestor arm
    reaches its revisions only through the recursive chain, which the planner
    cannot prove empty. ``revision IS NOT NULL`` folds to false for a bound
    NULL and drops the delta scans (a one-time filter under a generic plan).

    ``inline`` lets bounded readers push their entity predicates into repeated
    references. ``materialized`` forces large readers to build the effective
    set once before joining it. Project-wide readers otherwise retain the
    planner's default materialization choice.

    ``output_member_entity_ids_param`` bounds the final effective set after
    delta ranking and also bounds the persisted fast path. Unlike
    ``member_entity_filter_sql``, it is therefore safe for ordinary reads.

    Callers that pass ``member_entity_filter_sql`` never use the fast path:
    the filter applies to the delta rows BEFORE the walk ranks them (the
    checkpoint uses it to pick branch-exact winners), and filtering the
    persisted OUTPUT is not equivalent.
    """

    if inline and materialized:
        raise ValueError("membership CTE cannot be both inline and materialized")
    for value in (
        revision_param,
        chain_name,
        membership_name,
        *([output_member_entity_ids_param] if output_member_entity_ids_param else []),
    ):
        if _SQL_IDENTIFIER_RE.fullmatch(value) is None:
            raise ValueError(f"unsafe SQL identifier: {value!r}")
    ranked_name = f"{membership_name}_ranked"
    if _SQL_IDENTIFIER_RE.fullmatch(ranked_name) is None:
        raise ValueError(f"unsafe SQL identifier: {ranked_name!r}")
    canonical_latest_name = f"{membership_name}_canonical_latest"
    if _SQL_IDENTIFIER_RE.fullmatch(canonical_latest_name) is None:
        raise ValueError(f"unsafe SQL identifier: {canonical_latest_name!r}")
    self_override_predicate = (
        ""
        if include_self_overrides
        else "AND ranked.canonical_entity_id != ranked.member_entity_id"
    )
    member_entity_filter = (
        "" if member_entity_filter_sql is None else f"AND {member_entity_filter_sql}"
    )
    use_persisted = member_entity_filter_sql is None
    persisted_guard = (
        f"""
              AND NOT EXISTS (
                  SELECT 1
                  FROM entity_graph_effective_membership_completions persisted_guard
                  WHERE persisted_guard.revision_id = :{revision_param}
              )"""
        if use_persisted
        else ""
    )
    persisted_self_override_predicate = (
        ""
        if include_self_overrides
        else "AND persisted.canonical_entity_id != persisted.member_entity_id"
    )
    ranked_output_filter = (
        ""
        if output_member_entity_ids_param is None
        else f"AND ranked.member_entity_id = ANY(CAST(:{output_member_entity_ids_param} AS uuid[]))"
    )
    persisted_output_filter = (
        ""
        if output_member_entity_ids_param is None
        else "AND persisted.member_entity_id = "
        f"ANY(CAST(:{output_member_entity_ids_param} AS uuid[]))"
    )
    persisted_branch = (
        f"""
            UNION ALL
            SELECT
                persisted.canonical_entity_id,
                persisted.member_entity_id,
                persisted.membership_status,
                persisted.source_decision_id
            FROM entity_graph_effective_memberships persisted
            WHERE persisted.revision_id = :{revision_param}
              {persisted_self_override_predicate}
              {persisted_output_filter}"""
        if use_persisted
        else ""
    )
    delta_columns = """membership.revision_id,
                       membership.canonical_entity_id,
                       membership.member_entity_id,
                       membership.membership_status,
                       membership.source_decision_id"""
    delta_predicate = f"""AND membership.membership_status = 'merged'
                  AND membership.canonical_entity_id IS NOT NULL
                  {member_entity_filter}"""
    cte_materialization = ""
    if inline:
        cte_materialization = "NOT MATERIALIZED"
    elif materialized:
        cte_materialization = "MATERIALIZED"
    return f"""
        {chain_name} AS (
            SELECT revision.id, revision.parent_revision_id, revision.revision_number
            FROM entity_graph_revisions revision
            WHERE revision.id = :{revision_param}
              {persisted_guard}
            UNION ALL
            SELECT parent.id, parent.parent_revision_id, parent.revision_number
            FROM entity_graph_revisions parent
            JOIN {chain_name} child ON child.parent_revision_id = parent.id
            -- A parent is always numbered below its child; requiring it keeps a
            -- corrupt parent link from turning the walk into an endless loop.
            WHERE parent.revision_number < child.revision_number
        ),
        {ranked_name} AS (
            SELECT
                deltas.canonical_entity_id,
                deltas.member_entity_id,
                deltas.membership_status,
                deltas.source_decision_id,
                chain.revision_number,
                row_number() OVER (
                    PARTITION BY deltas.member_entity_id
                    ORDER BY chain.revision_number DESC
                ) AS row_number
            FROM (
                SELECT {delta_columns}
                FROM entity_graph_revision_memberships membership
                WHERE membership.revision_id = :{revision_param}
                  {delta_predicate}
                UNION ALL
                SELECT {delta_columns}
                FROM entity_graph_revision_memberships membership
                WHERE membership.revision_id = ANY(ARRAY(
                      SELECT ancestor.id FROM {chain_name} ancestor
                      WHERE ancestor.id != :{revision_param}
                  ))
                  AND EXISTS (
                      SELECT 1 FROM {chain_name} ancestor
                      WHERE ancestor.id != :{revision_param}
                  )
                  {delta_predicate}
            ) deltas
            JOIN {chain_name} chain ON chain.id = deltas.revision_id
            WHERE TRUE
              AND CAST(:{revision_param} AS uuid) IS NOT NULL
              {persisted_guard}
        ),
        {canonical_latest_name} AS (
            SELECT
                ranked.canonical_entity_id,
                max(ranked.revision_number) AS revision_number
            FROM {ranked_name} ranked
            WHERE ranked.row_number = 1
            GROUP BY ranked.canonical_entity_id
        ),
        {membership_name} AS {cte_materialization} (
            SELECT
                ranked.canonical_entity_id,
                ranked.member_entity_id,
                ranked.membership_status,
                ranked.source_decision_id
            FROM {ranked_name} ranked
            LEFT JOIN {canonical_latest_name} canonical_use
              ON canonical_use.canonical_entity_id = ranked.member_entity_id
            WHERE ranked.row_number = 1
              {self_override_predicate}
              {ranked_output_filter}
              AND (
                  canonical_use.revision_number IS NULL
                  OR canonical_use.revision_number <= ranked.revision_number
              )
            {persisted_branch}
        )
    """


__all__ = ["effective_revision_membership_cte"]
