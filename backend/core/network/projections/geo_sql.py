"""The geographic SQL the placement gate and the read models share.

Three surfaces ask the same two questions of the same two tables: which
placement row does this request see for an entity, and which entity types
declare a binding at all. The placement writer
(``core/network/projections/geo_placement``), the binary header's
placement-reason breakdown (``binary/space_queries``) and the geographic API
reads (``api/network/geo``) each need one or both.

The DISTINCT ON tiebreak IS the branch-shadowing rule: a branch working copy
ordered before the Main row is what makes a branch edit shadow Main's
placement. Written out three times, a future overlay change fixes one surface
and silently leaves the placement gate and the read model disagreeing about
what is on the map, which is the same silently-wrong-map failure the whole
feature is built around. So it is written here once.

Two overlay flavours exist and both are legitimate, which is why the predicate
is a parameter rather than baked in:

*Projection-scoped.* The placement writer and the binary builders run on a
worker where the ambient branch scope is whatever the drain last set. The
projection ROW is the only statement of which branch its coordinates belong to,
so those callers bind ``:project_branch_id`` from the projection and pass
:func:`projection_branch_overlay_sql`.

*Request-scoped.* The API reads run inside a request whose checked-out branch
lives in a contextvar, so they pass
``branch_scope.branch_overlay_predicate_sql``. That helper reads the contextvar
when it is CALLED, so a caller must build its statement per request rather than
folding it into a module constant.

``api/network/geo`` spells its overlay as base-table predicates plus an
anti-join instead of calling in here, because its filters have to reach
``ix_entity_geo_positions_bbox``. That is a different SQL shape for the same
rule. The binding-visibility half is NOT re-spelled there: region-select and
the placement report each build :func:`bound_types_cte` from this module and
join it, so the read models and the placement gate share one answer to "does
this type have a binding I can see".
"""

from __future__ import annotations

from typing import Sequence

from backend.core.ontology.branch_visibility import branch_owned_sql, main_owned_sql

_PLACEMENTS_TABLE = "entity_geo_positions"
_TYPES_TABLE = "entity_type_definitions"


def projection_branch_overlay_sql(alias: str, *, table: str) -> str:
    """Overlay predicate for a read scoped to a projection's own branch.

    Main rows plus that branch's rows, branch winning. It has to be an overlay
    rather than exact branch scope: the projection's entity stage selects only
    Main-owned entities, so a branch projection is built from
    MAIN entities and exact scope would hide their Main placements entirely.

    ``table`` is required because Main's rows of a layered table include the
    rows of every merged member branch: a merge joins the branch to Main
    without relabelling its placements, so a predicate without the membership
    arm hides every coordinate a merged branch wrote.
    """

    return f"({main_owned_sql(alias, table=table)} OR {branch_owned_sql(alias, table=table)})"


#: The projection-scoped overlays of the two tables, spelled once with their table.
PROJECTION_TYPES_OVERLAY = projection_branch_overlay_sql("definition", table=_TYPES_TABLE)
PROJECTION_PLACEMENTS_OVERLAY = projection_branch_overlay_sql("geo", table=_PLACEMENTS_TABLE)


def visible_placements_cte(
    *,
    columns: Sequence[str],
    branch_predicate: str,
    placed_only: bool = False,
    extra_predicates: Sequence[str] = (),
    bound_types_only: bool = False,
) -> str:
    """The ``visible_placements`` CTE body, aliased ``geo``.

    ``columns`` are bare column names on ``entity_geo_positions``; every caller
    selects ``entity_id`` plus whatever it reads, and selecting only those keeps
    the CTE narrow enough for the index to carry it. ``extra_predicates`` are
    raw SQL fragments applied to the BASE table inside the CTE, which is where a
    bounding-box filter has to sit for ``ix_entity_geo_positions_bbox`` to drive
    the scan rather than filtering a materialized result afterwards.

    ``placed_only`` filters ABOVE the overlay, not inside it, and the
    distinction is the shadowing rule itself. Inside, a branch row that is not
    ``placed`` is dropped before the ``DISTINCT ON`` picks a winner, so the Main
    row it was supposed to shadow surfaces and the branch's map shows a
    coordinate the branch has retracted. Shadowing is by identity alone: a
    branch row shadows its Main row whatever it says. (``api/network/geo``
    reaches the same conclusion through an anti-join, for the same reason.)

    ``bound_types_only`` restricts the overlay to entities whose type carries a
    ``geo_binding`` IN THE READER'S SCOPE, and requires the caller to emit
    :func:`bound_types_cte` in the same ``WITH``. Without it, unbinding a type
    inside a branch cannot take its facilities off that branch's map: the
    branch can only delete its OWN placement rows, and Main's rows -- written
    when Main still had the binding -- come straight back through the overlay.
    The placement is only real if the binding that produced it is visible too.
    """

    selected = ",\n               ".join(f"overlay.{name}" for name in ("entity_id", *columns))
    inner_selected = ",\n                   ".join(
        f"geo.{name}" for name in ("entity_id", "placement_status", *columns)
    )
    conditions = [
        "geo.project_id = :project_id",
        "geo.tenant_id IS NOT DISTINCT FROM :tenant_id",
        branch_predicate,
    ]
    conditions.extend(extra_predicates)
    where = "\n               AND ".join(conditions)
    bound_join = (
        """
              JOIN entities geo_entity ON geo_entity.id = geo.entity_id
              JOIN bound_types geo_bound_type
                ON geo_bound_type.name = geo_entity.entity_type
               AND geo_bound_type.geo_binding <> '{}'::jsonb"""
        if bound_types_only
        else ""
    )
    placed_filter = "\n         WHERE overlay.placement_status = 'placed'" if placed_only else ""
    return f"""
    visible_placements AS (
        SELECT {selected}
          FROM (
            SELECT DISTINCT ON (geo.entity_id)
                   {inner_selected}
              FROM {_PLACEMENTS_TABLE} geo{bound_join}
             WHERE {where}
             ORDER BY geo.entity_id, ({main_owned_sql("geo", table=_PLACEMENTS_TABLE)}) ASC
          ) overlay{placed_filter}
    )
"""


def bound_types_select(*, branch_predicate: str) -> str:
    """Every type in the registry with its declared binding, aliased ``definition``.

    Read from the TYPE registry rather than from placement rows on purpose: an
    entity reclassified into a bound type may have no placement row of any
    status, and counting placement rows would report zero for exactly the case
    where a whole type is missing from the map.
    """

    return f"""
        SELECT DISTINCT ON (definition.name)
               definition.name AS name,
               definition.geo_binding AS geo_binding
          FROM {_TYPES_TABLE} definition
         WHERE definition.project_id = :project_id
           AND definition.tenant_id IS NOT DISTINCT FROM :tenant_id
           AND {branch_predicate}
         ORDER BY definition.name, ({main_owned_sql("definition", table=_TYPES_TABLE)}) ASC
"""


def bound_types_cte(*, branch_predicate: str) -> str:
    """:func:`bound_types_select` wrapped as a ``bound_types`` CTE."""

    return f"""
    bound_types AS ({bound_types_select(branch_predicate=branch_predicate)}    )
"""


__all__ = [
    "PROJECTION_PLACEMENTS_OVERLAY",
    "PROJECTION_TYPES_OVERLAY",
    "bound_types_cte",
    "bound_types_select",
    "projection_branch_overlay_sql",
    "visible_placements_cte",
]
