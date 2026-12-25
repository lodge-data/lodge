"""Transform-centric dependency-graph service.

Walks a project's transforms and emits a transform→transform
DAG: an edge from A to B exists when A's materialized output
appears in B's ``inputs`` list. The general lineage walker
shows the full asset-level graph (transform → output
datatable → next transform's input slot); this module collapses
that to direct transform-pair edges so the operator can see
"if I edit transform X, what other transforms need to re-run?"
without scanning through the intermediate datatable nodes.

Why a separate service vs. reusing the lineage walker:

- The lineage walker is asset-centric: it returns nodes
  for entities, documents, datatables, etc. mixed in with
  transforms. Filtering/collapsing client-side would still
  fetch + serialize the intermediate asset rows, which in a
  project with 50 transforms producing 50 datatables doubles
  the response payload for no rendering benefit.
- The transform→transform shape needs operator-meaningful node
  metadata (``kind``, ``schedule_cron``, ``output_asset_id``)
  that the polymorphic lineage walker doesn't carry.

What's intentionally NOT modeled here:

- Cycles. The model's ``inputs`` JSONB allows a misconfigured
  transform whose output is also referenced as its own input.
  We don't reject cycles — the graph view rendering decides
  how to display them. The asset-edge layer has its
  own cycle detection for the lineage walker; this is a flat
  pair list, not a walker, so cycles are returned as-is.
- Cross-project edges. Transform inputs are project-scoped at
  authoring time (the input resolver enforces this);
  we trust that gate and don't re-validate here.
- Archived transforms. The default query filters them out;
  callers who want to see archived transforms can pass
  ``include_archived=True``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

from sqlmodel import Session, col, select

from backend.models.transforms import Transform


@dataclass(frozen=True)
class TransformNode:
    """One transform node in the dependency graph."""

    id: uuid.UUID
    display_name: str
    kind: str
    output_asset_kind: Optional[str]
    output_asset_id: Optional[uuid.UUID]
    schedule_cron: Optional[str]
    archived_at: Optional[datetime]


@dataclass(frozen=True)
class TransformEdge:
    """One directed edge: ``from_transform`` produces an asset
    that ``to_transform`` consumes.

    ``via_asset_kind`` + ``via_asset_id`` carry the intermediate
    asset so a UI tooltip can render "feeds into via dataset
    X" without a follow-up fetch."""

    from_transform_id: uuid.UUID
    to_transform_id: uuid.UUID
    via_asset_kind: str
    via_asset_id: uuid.UUID


@dataclass(frozen=True)
class DependencyGraph:
    nodes: list[TransformNode]
    edges: list[TransformEdge]


def build_dependency_graph(
    session: Session,
    project_id: uuid.UUID,
    *,
    include_archived: bool = False,
) -> DependencyGraph:
    """Build the transform→transform DAG for one project.

    One SELECT for the transform set + a Python pass to wire
    edges. With the typical project-scale of <200 transforms,
    the in-Python join is well under a millisecond and avoids
    a recursive CTE that would have to walk the JSONB inputs
    column on the SQL side.
    """
    stmt = select(Transform).where(Transform.project_id == project_id)
    if not include_archived:
        # ``archived_at`` may be NULL for never-archived rows;
        # ``IS NULL`` is the canonical "not archived" predicate.
        # ``col()`` from sqlmodel is the type-safe wrapper that
        # binds the model attribute and gives mypy the right
        # ``.is_()`` overload — ``column("archived_at")`` would
        # be an unbound textual reference that's ambiguous in
        # multi-join contexts (the access_requests pattern uses
        # the same ``col()`` wrapper).
        stmt = stmt.where(col(Transform.archived_at).is_(None))
    rows = list(session.scalars(stmt))

    nodes: list[TransformNode] = [
        TransformNode(
            id=t.id,
            display_name=t.display_name,
            kind=t.kind,
            output_asset_kind=t.output_asset_kind,
            output_asset_id=t.output_asset_id,
            schedule_cron=t.schedule_cron,
            archived_at=t.archived_at,
        )
        for t in rows
    ]

    # Index transforms by (output_kind, output_id) for the edge
    # join below. A transform that hasn't materialized yet has
    # ``output_asset_*`` NULL and isn't a valid edge source.
    by_output: dict[tuple[str, uuid.UUID], uuid.UUID] = {}
    for t in rows:
        if t.output_asset_kind is not None and t.output_asset_id is not None:
            by_output[(t.output_asset_kind, t.output_asset_id)] = t.id

    edges: list[TransformEdge] = []
    seen_pairs: set[tuple[uuid.UUID, uuid.UUID, str, uuid.UUID]] = set()
    for t in rows:
        for entry in t.inputs or []:
            in_kind = entry.get("kind")
            in_id_raw = entry.get("id")
            if not in_kind or not in_id_raw:
                continue
            try:
                in_id = uuid.UUID(str(in_id_raw))
            except (ValueError, TypeError):
                # Placeholder ids from transform templates use
                # the literal "<replace-with-datatable-id>"
                # sentinel — not a UUID. Skip without raising.
                continue
            producer_id = by_output.get((in_kind, in_id))
            if producer_id is None:
                # The input asset wasn't produced by another
                # transform in this project (e.g. a DataTable
                # uploaded directly via /tables/upload). No
                # transform→transform edge to emit.
                continue
            if producer_id == t.id:
                # Self-loop (a transform whose output is also
                # its input). The model layer doesn't reject
                # these; the graph reports them as-is so the UI
                # can flag the pathology.
                pass
            key = (producer_id, t.id, in_kind, in_id)
            if key in seen_pairs:
                continue
            seen_pairs.add(key)
            edges.append(
                TransformEdge(
                    from_transform_id=producer_id,
                    to_transform_id=t.id,
                    via_asset_kind=in_kind,
                    via_asset_id=in_id,
                )
            )

    return DependencyGraph(nodes=nodes, edges=edges)


__all__ = [
    "DependencyGraph",
    "TransformEdge",
    "TransformNode",
    "build_dependency_graph",
]
