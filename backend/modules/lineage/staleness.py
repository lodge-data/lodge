"""Lineage-based staleness detection.

Given a page of assets, decide for each one whether its contents reflect
the latest inputs, and if not, whether this asset's own step must run or
a step further up must run first.

Every node ``N`` has a *latest materialization* ``t(N)``: the newest
``asset_materializations.emitted_at`` for it. ``t(N)`` is also when the
step producing ``N`` last consumed its inputs. An edge ``P -> N`` is
*behind* when both have a materialization and ``t(P) > t(N)``: ``P``
changed after ``N`` last read it.

Status values:

- ``unknown``          -- ``X`` has no materialization, so nothing can be
                          judged. Rendered as a neutral "no data" state.
- ``stale``            -- some direct edge ``P -> X`` is behind. ``X``'s own
                          mapping/transform needs to run.
- ``upstream_pending`` -- ``X`` is not stale, but a *strict ancestor* ``S``
                          of ``X`` is stale: there is a path
                          ``P -> S -> ... -> X`` whose first edge
                          ``P -> S`` is behind and that is at most
                          :data:`MAX_LINEAGE_DEPTH` edges long. When ``S``
                          runs, its output is newer than its consumer, and
                          the change cascades down to ``X``. ``S`` is the
                          step that must run; the nearest such ``S`` is
                          reported as ``pending_on``.
- ``fresh``            -- none of the above.

Every comparison is hop by hop: a producer is compared against the
materialization of the step that consumes it, never against ``X``. So a
refresh that the intermediate already absorbed (``t(A) < t(B)`` for
``A -> B -> X``) never marks ``X``, and an unabsorbed refresh far up
(``t(A) > t(B)``) marks ``X`` pending even when ``t(A) < t(X)``. The edges
between ``S`` and ``X`` need not be behind themselves: an intermediate
that ran after ``S`` last ran still consumed ``S``'s old output.

Intermediates without a materialization are walked through (they cannot
be behind, but a stale node above them still reaches ``X``). Cycles are
harmless: the walk and the propagation both deduplicate nodes.

Bounded, batched reads per page:

1. The latest materialization of the page's refs. A ref without one is
   ``unknown`` regardless of its inputs, so it needs no lineage walk.
2. At most :data:`MAX_LINEAGE_DEPTH` upstream frontier queries. Each
   visible node is expanded once, regardless of how many paths reach it.
   Every query retains the endpoint policies and branch/tenant scope and
   collapses repeated row-locator evidence into distinct endpoint pairs.
3. The latest materialization of every additional node found, one backward
   index probe per node on
   ``(tenant_id, asset_kind, asset_id, emitted_at)``.

The classification itself is a breadth-first propagation in Python over
the distinct nodes the walk returns.
"""

from __future__ import annotations

import uuid
from collections import deque
from dataclasses import dataclass
from datetime import datetime
from enum import StrEnum
from typing import Optional

import sqlalchemy as sa
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import aliased
from sqlmodel import Session, col

from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.assets.edges import AssetEdge
from backend.models.assets.materializations import AssetMaterialization
from backend.modules.permissions.tenant_clause import tenant_clause

#: Longest producer path examined, in edges from the asset on the page.
#: A stale ancestor counts when its newer producer is at most this many
#: edges above the asset.
MAX_LINEAGE_DEPTH = 8


class StalenessStatus(StrEnum):
    FRESH = "fresh"
    STALE = "stale"
    UPSTREAM_PENDING = "upstream_pending"
    UNKNOWN = "unknown"


_Ref = tuple[str, uuid.UUID]


@dataclass(frozen=True)
class StalenessVerdict:
    status: StalenessStatus
    #: Nearest stale ancestor whose step must run, for ``upstream_pending``.
    pending_on: Optional[_Ref] = None
    #: This asset's latest materialization, already read for the verdict.
    materialized_at: Optional[datetime] = None


def compute_staleness(
    session: Session,
    refs: list[_Ref],
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> dict[_Ref, StalenessStatus]:
    """Classify each ref; see the module docstring for the definitions."""
    return {
        ref: verdict.status
        for ref, verdict in compute_staleness_verdicts(session, refs, tenant_id=tenant_id).items()
    }


def compute_staleness_verdicts(
    session: Session,
    refs: list[_Ref],
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> dict[_Ref, StalenessVerdict]:
    """Classify each ref and name the step an ``upstream_pending`` one waits on.

    Returns a dict keyed on ``(asset_kind, asset_id)``. Assets with no
    materialization return ``UNKNOWN``: the absence of an event is the
    absence of evidence, not evidence of freshness.

    ``tenant_id=None`` matches NULL-tenant rows only (pre-backfill
    convention matching the rest of the module).
    """
    if not refs:
        return {}
    latest = _latest_materializations(session, set(refs), tenant_id=tenant_id)
    if not latest:
        return {ref: StalenessVerdict(StalenessStatus.UNKNOWN) for ref in refs}
    edges = _upstream_edges(session, list(latest), tenant_id=tenant_id)
    nodes: set[_Ref] = set()
    for down, up in edges:
        nodes.add(down)
        nodes.add(up)
    additional_nodes = nodes.difference(refs)
    if additional_nodes:
        latest.update(_latest_materializations(session, additional_nodes, tenant_id=tenant_id))

    producers: dict[_Ref, list[_Ref]] = {}
    consumers: dict[_Ref, list[_Ref]] = {}
    for down, up in edges:
        producers.setdefault(down, []).append(up)
        consumers.setdefault(up, []).append(down)

    def is_stale(node: _Ref) -> bool:
        own = latest.get(node)
        return own is not None and any(
            (produced := latest.get(up)) is not None and produced > own
            for up in producers.get(node, ())
        )

    # Multi-source BFS down from every stale node: the first source to
    # reach a node is its nearest stale ancestor. Sorting the sources makes
    # ties deterministic.
    stale_nodes = sorted((node for node in producers if is_stale(node)), key=_ref_sort_key)
    nearest: dict[_Ref, tuple[_Ref, int]] = {node: (node, 0) for node in stale_nodes}
    queue = deque(stale_nodes)
    while queue:
        node = queue.popleft()
        source, distance = nearest[node]
        if distance >= MAX_LINEAGE_DEPTH - 1:
            continue
        for consumer in consumers.get(node, ()):
            if consumer not in nearest:
                nearest[consumer] = (source, distance + 1)
                queue.append(consumer)

    out: dict[_Ref, StalenessVerdict] = {}
    for ref in refs:
        own = latest.get(ref)
        reached = nearest.get(ref)
        if own is None:
            out[ref] = StalenessVerdict(StalenessStatus.UNKNOWN)
        elif reached is None:
            out[ref] = StalenessVerdict(StalenessStatus.FRESH, materialized_at=own)
        elif reached[1] == 0:
            out[ref] = StalenessVerdict(StalenessStatus.STALE, materialized_at=own)
        else:
            out[ref] = StalenessVerdict(
                StalenessStatus.UPSTREAM_PENDING, pending_on=reached[0], materialized_at=own
            )
    return out


def _ref_sort_key(ref: _Ref) -> tuple[str, str]:
    return (ref[0], str(ref[1]))


def _ref_rows(refs: list[_Ref], name: str) -> sa.TableValuedAlias:
    """``unnest(kinds, ids)`` as a derived table.

    Array parameters keep the compiled statement cacheable (a literal
    ``VALUES`` or ``IN`` list recompiles per page size) and give the
    planner an exact row estimate.
    """
    return (
        sa.func.unnest(
            sa.bindparam(f"{name}_kinds", [kind for kind, _ in refs], type_=ARRAY(sa.String)),
            sa.bindparam(f"{name}_ids", [ref_id for _, ref_id in refs], type_=ARRAY(sa.Uuid)),
        )
        .table_valued("kind", "id")
        .render_derived(name=name)
    )


def _upstream_edges(
    session: Session,
    refs: list[_Ref],
    *,
    tenant_id: Optional[uuid.UUID],
) -> set[tuple[_Ref, _Ref]]:
    """Distinct visible edges, expanding each node once at its nearest depth.

    An edge-based recursive work table repeats the same upstream lookup for
    every incoming edge, before its UNION can remove duplicates. Shared
    producers therefore repeat expensive endpoint-policy checks hundreds of
    times. Breadth-first frontiers visit each node at its minimum distance
    from any requested ref, while retaining every edge within the depth cap.

    Branch visibility is explicit because the ambient ORM hook does not
    scope the table inside the lateral query.
    """
    edge_scope = sa.and_(
        tenant_clause(AssetEdge.tenant_id, tenant_id),
        branch_scope_clause(AssetEdge),
    )
    edges: set[tuple[_Ref, _Ref]] = set()
    expanded: set[_Ref] = set()
    frontier = set(refs)
    for _ in range(MAX_LINEAGE_DEPTH):
        if not frontier:
            break
        expanded.update(frontier)
        nodes = _ref_rows(sorted(frontier, key=_ref_sort_key), "staleness_frontier")
        # Keep each frontier lookup as an index probe rather than a hash
        # join over the tenant's entire edge table.
        producers = (
            sa.select(col(AssetEdge.upstream_kind), col(AssetEdge.upstream_id))
            .where(col(AssetEdge.downstream_kind) == nodes.c.kind)
            .where(col(AssetEdge.downstream_id) == nodes.c.id)
            .where(edge_scope)
            .distinct()
            .lateral("producers")
        )
        stmt = sa.select(
            nodes.c.kind.label("down_kind"),
            nodes.c.id.label("down_id"),
            producers.c.upstream_kind.label("up_kind"),
            producers.c.upstream_id.label("up_id"),
        ).select_from(nodes.join(producers, sa.true()))
        rows = session.execute(stmt).all()
        found = {((row.down_kind, row.down_id), (row.up_kind, row.up_id)) for row in rows}
        edges.update(found)
        frontier = {up for _, up in found}.difference(expanded)
    return edges


def _latest_materializations(
    session: Session,
    nodes: set[_Ref],
    *,
    tenant_id: Optional[uuid.UUID],
) -> dict[_Ref, datetime]:
    """Latest ``emitted_at`` per node: one backward index probe each.

    A ``LATERAL ... ORDER BY emitted_at DESC LIMIT 1`` stops at the first
    visible row, where ``MAX() GROUP BY`` would read every materialization
    of long-lived producers (connectors and datatables accumulate
    thousands).
    """
    node_rows = _ref_rows(sorted(nodes, key=_ref_sort_key), "staleness_nodes")
    mat = aliased(AssetMaterialization)
    newest = (
        sa.select(col(mat.emitted_at))
        .where(col(mat.asset_kind) == node_rows.c.kind)
        .where(col(mat.asset_id) == node_rows.c.id)
        .where(tenant_clause(mat.tenant_id, tenant_id))
        .where(branch_scope_clause(mat))
        .order_by(col(mat.emitted_at).desc())
        .limit(1)
        .lateral("newest")
    )
    stmt = sa.select(node_rows.c.kind, node_rows.c.id, newest.c.emitted_at).select_from(
        node_rows.join(newest, sa.true())
    )
    return {(row.kind, row.id): row.emitted_at for row in session.execute(stmt).all()}
