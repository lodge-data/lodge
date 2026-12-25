"""Which rule firings, and which of their operation runs, a request can see.

TWO TABLES WITH OPPOSITE BRANCH CONTRACTS, JOINED IN ONE STATEMENT. That is
the whole reason this module exists, and getting it wrong fails silently in
both directions:

``operational_rule_firings`` is NOT in ``EXACT_BRANCH_SCOPE_TABLES``, so it is
an OVERLAY table: inside a branch a reader sees Main's rows AND the branch's.
That is right for a branch built on top of Main and wrong the moment both
exist for one occurrence. The dispatcher stamps the ambient branch on the row
and keys the claim on ``(rule_id, occurrence_key, project_branch_id)`` with
NULLS NOT DISTINCT, which is precisely a statement that the Main row and the
branch row for the SAME occurrence coexist. Read through the overlay alone,
that firing is not missing and not forbidden -- it is DOUBLED, one alert drawn
twice on one facility, and a ``count(*)`` test passes while the map lies. So
the Main row is shadowed by an anti-join on the occurrence identity.

``ontology_operation_runs`` IS in that list, so it is EXACTLY scoped: an ORM
select inside a branch sees the branch's runs and NOTHING ELSE. Join a run to
a firing through the ORM and every Main firing loses its run the instant
anybody opens a branch -- the alert survives, its "what did the system
actually do" half vanishes, and the surface degrades to "something fired" with
no way to tell an approval from a failure. That is why the join is raw SQL
carrying its own overlay predicate rather than an ORM relationship.

The anti-join subquery carries NO PREDICATE BEYOND IDENTITY, the same rule
``operations/state_scope`` and ``modules/ontology/geo/containment.placement_scope_sql`` state
for the same reason: add the caller's filters to it and a branch row that
fails the filter stops shadowing its Main counterpart, so Main's answer
reappears as the branch's.

The identity is ``(rule_id, occurrence_key)`` and not the firing's own id,
because a branch firing is a SEPARATE ROW with its own id claiming the same
occurrence -- exactly what the unique index says. Shadowing on id would shadow
nothing at all.
"""

from __future__ import annotations

from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql


def rule_firing_scope_sql(alias: str) -> str:
    """Visible ``operational_rule_firings`` rows, as predicates on the table.

    Main rows plus the checked-out branch's, branch winning per occurrence.

    The tenant test is spelled out rather than written ``IS NOT DISTINCT
    FROM``: that operator is not btree-searchable, so it would break the
    leading column pair of the firing indexes. Same form the placement and
    object-state scopes use.
    """

    tenant = f"(:tenant_id IS NULL AND {alias}.tenant_id IS NULL) OR {alias}.tenant_id = :tenant_id"
    scope = f"""
        {alias}.project_id = :project_id
       AND ({tenant})"""
    main_owned = main_owned_sql(alias, table="operational_rule_firings")
    if current_project_branch_id() is None:
        return f"""{scope}
       AND {main_owned}"""
    branch_owned = branch_owned_sql(
        alias, param="current_project_branch_id", table="operational_rule_firings"
    )
    shadow_owned = branch_owned_sql(
        "shadow", param="current_project_branch_id", table="operational_rule_firings"
    )
    return f"""{scope}
       AND (
            {branch_owned}
            OR (
                {main_owned}
                AND NOT EXISTS (
                    SELECT 1
                      FROM operational_rule_firings shadow
                     WHERE shadow.rule_id = {alias}.rule_id
                       AND shadow.occurrence_key = {alias}.occurrence_key
                       AND {shadow_owned}
                )
            )
       )"""


def operation_run_join_sql(*, run_alias: str, firing_alias: str) -> str:
    """The ``LEFT JOIN`` from a firing to the run it produced.

    LEFT, always. A firing with no run is not an anomaly to be filtered away:
    a skipped firing never made one, and a firing that FAILED before it could
    is the most important row this surface carries. An inner join would delete
    exactly the alerts that matter.

    The branch predicate is the overlay rather than the exact scope the ORM
    would apply, for the reason in the module docstring: a Main firing points
    at a Main run, and inside a branch the exact scope hides it. Matching on a
    run id already pins one row, so the predicate's remaining job is to refuse
    a run belonging to some OTHER branch.
    """

    branch = main_owned_sql(run_alias, table="ontology_operation_runs")
    if current_project_branch_id() is not None:
        run_owned = branch_owned_sql(
            run_alias, param="current_project_branch_id", table="ontology_operation_runs"
        )
        branch = f"({branch} OR {run_owned})"
    return f"""
          LEFT JOIN ontology_operation_runs {run_alias}
                 ON {run_alias}.id = {firing_alias}.operation_run_id
                AND {branch}"""


__all__ = ["operation_run_join_sql", "rule_firing_scope_sql"]
