"""Active graph revision membership as SQL fragments for entity visibility reads."""

from __future__ import annotations

from backend.modules.ontology.identity_resolution.revisions.revision_sql import (
    effective_revision_membership_cte,
)

# The indentation inside these fragments is part of the statement text.
#
# The effective set is the ``include_self_overrides`` superset, so it holds
# rows whose canonical is their own member (the entity is its own survivor;
# such a row also outranks an older merge of that entity while the walk ranks
# deltas). A self row hides nothing, so every visibility arm ignores it;
# otherwise the surviving entity disappears from every list.
_SET_BASED_JOIN = """
              LEFT JOIN {membership_name} membership
                ON membership.member_entity_id = entity_row.id
               AND membership.canonical_entity_id != membership.member_entity_id
            """
_POINT_LOOKUP_FILTER = """
              AND NOT CASE WHEN EXISTS (
                SELECT 1 FROM entity_graph_effective_membership_completions
                WHERE revision_id = :active_revision_id
                  AND membership_count = 0
              ) THEN FALSE WHEN EXISTS (
                SELECT 1 FROM entity_graph_effective_membership_completions
                WHERE revision_id = :active_revision_id
              ) THEN EXISTS (
                SELECT 1 FROM entity_graph_effective_memberships membership
                WHERE membership.revision_id = :active_revision_id
                  AND membership.member_entity_id = entity_row.id
                  AND membership.canonical_entity_id != membership.member_entity_id
                OFFSET 0
              ) ELSE entity_row.id IN (
                SELECT member_entity_id FROM {membership_name}
                WHERE canonical_entity_id != member_entity_id
              ) END
            """


def revision_membership_sql(*, set_based: bool, cte_prefix: str = "") -> tuple[str, str, str]:
    """``(cte, join, filter)`` hiding merged revision members from ``entity_row``.

    Large explicit cohorts (``set_based``) pay once to build the certified
    effective set, then use a hash anti-join instead of tens of thousands of
    correlated index probes. Small pages retain indexed point lookups, with the
    historical fallback in the same statement so concurrent pruning loses no
    rows. The statement binds ``:active_revision_id`` (and ``:entity_ids`` when
    set-based).
    """

    membership_name = f"{cte_prefix}effective_revision_memberships"
    membership_cte = effective_revision_membership_cte(
        include_self_overrides=True,
        chain_name=f"{cte_prefix}revision_chain",
        membership_name=membership_name,
        inline=not set_based,
        materialized=set_based,
        output_member_entity_ids_param=("entity_ids" if set_based else None),
    )
    if set_based:
        return (
            membership_cte,
            _SET_BASED_JOIN.replace("{membership_name}", membership_name),
            "\n  AND membership.member_entity_id IS NULL\n",
        )
    return (
        membership_cte,
        "",
        _POINT_LOOKUP_FILTER.replace("{membership_name}", membership_name),
    )


__all__ = ["revision_membership_sql"]
