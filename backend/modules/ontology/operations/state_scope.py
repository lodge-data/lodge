"""Which operational-state rows a request can see.

``ontology_object_states`` is NOT in ``EXACT_BRANCH_SCOPE_TABLES`` -- only its
transition log is. That asymmetry is the whole reason this module exists, and
it fails in the direction that is hardest to notice.

An exactly-scoped table is filtered by the ORM to the checked-out branch, so
inside a branch you see the branch's rows and nothing else. An overlaid table
is not: the select hook widens the predicate to "Main OR this branch", which
is right for reading a branch built on top of Main, and wrong the moment BOTH
exist for one entity. A branch that has moved an object into ``quarantined``
still has Main's ``in_transit`` row sitting underneath it, and both match. The
row is not missing and it is not forbidden -- it is DOUBLED, and a naive
``count(*)`` test passes while the map colours one facility two states and
whichever arrives last wins.

So the shadowing is spelled out here as an anti-join, in the same shape
``modules/ontology/geo/containment.placement_scope_sql`` uses for placements,
and for the same
reason: one statement of the rule that every operational read imports rather
than each one re-deriving it.

The anti-join subquery carries NO PREDICATE BEYOND IDENTITY. That is the part
that looks like an omission and is not. Add the caller's filters to it -- a
state name, an entity-type restriction, a time bound -- and a branch row that
fails the filter stops shadowing its Main counterpart, so Main's answer
reappears as the branch's. A branch row shadows its Main row whatever it says.
"""

from __future__ import annotations

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql


def object_state_scope_sql(alias: str) -> str:
    """Visible ``ontology_object_states`` rows, as predicates on the base table.

    Main rows plus the checked-out branch's, branch winning.

    The tenant test is written out rather than as ``IS NOT DISTINCT FROM``:
    that operator is not btree-searchable, so it would break the leading
    ``(tenant_id, entity_id)`` pair of ``uq_ontology_object_state_entity`` at
    its first column. Same form the placement scope uses.
    """

    tenant = f"(:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id"
    scope = f"""
        {alias}.project_id = :project_id
       AND ({tenant})"""
    main_owned = main_owned_sql(alias, table="ontology_object_states")
    if current_project_branch_id() is None:
        return f"""{scope}
       AND {main_owned}"""
    branch_owned = branch_owned_sql(
        alias, param="current_project_branch_id", table="ontology_object_states"
    )
    shadow_owned = branch_owned_sql(
        "shadow", param="current_project_branch_id", table="ontology_object_states"
    )
    return f"""{scope}
       AND (
            {branch_owned}
            OR (
                {main_owned}
                AND NOT EXISTS (
                    SELECT 1
                      FROM ontology_object_states shadow
                     WHERE shadow.entity_id = {alias}.entity_id
                       AND {shadow_owned}
                )
            )
       )"""


__all__ = ["object_state_scope_sql"]
