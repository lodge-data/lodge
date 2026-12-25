"""Storage helpers for persisted network graph projections."""

from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import func, text
from sqlmodel import Session, col, select

from backend.core.network.projections.inputs_watermark import INPUTS_AS_OF_KEY
from backend.core.network.projections.layer_scope import (
    GraphLayer,
    current_graph_layer,
    graph_layer_scope,
)
from backend.core.ontology.branch_scope import current_project_branch_id
from backend.core.ontology.branch_visibility import owned_by_clause
from backend.models.workspaces.network_graph_projections import (
    NetworkGraphProjection,
)

#: The ``graph_signature`` of an invalidated projection: no source digest has it.
_INVALIDATED_SIGNATURE_PREFIX = "invalidated:"


def load_network_graph_projection(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> NetworkGraphProjection | None:
    """The projection the CHECKED-OUT BRANCH may read: its own, else Main's.

    The branch predicate is spelled out here rather than left to the ambient
    select listener (``branch_scope._scope_project_branch_selects``), for two
    reasons.

    The first is that the projection is no longer branch-neutral. The stages
    build from the branch overlay (Main rows plus the projection's branch), so
    a branch projection carries the branch's own graph, and
    ``apply_geo_placement`` adds branch-owned coordinates --
    ``geo_x``/``geo_y``/``geo_lod_rank`` come from the branch overlay of
    ``entity_geo_positions``, keyed on the PROJECTION's branch, and on a
    facilities map a coordinate is the most sensitive column in the row. A
    read model that carries branch-owned data must not be selected by a
    predicate that a future ``include_all_project_branches`` execution option,
    or a rewrite of this query into raw SQL, would silently drop.

    The second is ordering. The listener admits Main's rows inside a branch (it
    has to: a branch projection is built from MAIN entities), so ``ORDER BY
    updated_at DESC`` alone hands a branch Main's projection whenever Main was
    rematerialized more recently -- including when the branch has a projection
    of its own, carrying its own placements. The branch then renders Main's
    coordinates while ``geo_placement_is_current`` compares against the branch
    the PROJECTION belongs to and reports the map current. Preference by branch,
    not by clock, is what removes that.

    Main's projection stays the fallback for a branch that has none, so the
    relational pane's behaviour is unchanged: a branch renders the same graph it
    rendered before rather than reporting ``missing`` and blocking on a
    recompute. What a branch never sees is a SIBLING branch's projection, and
    what Main never sees is any branch's.
    """

    branch_id = current_project_branch_id()
    projection = _newest_projection(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        project_branch_id=branch_id,
    )
    if projection is None and branch_id is not None:
        projection = _newest_projection(
            session,
            project_id=project_id,
            tenant_id=tenant_id,
            project_branch_id=None,
        )
    return projection


def _newest_projection(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    project_branch_id: uuid.UUID | None,
) -> NetworkGraphProjection | None:
    stmt = (
        select(NetworkGraphProjection)
        .where(col(NetworkGraphProjection.project_id) == project_id)
        .where(
            func.coalesce(NetworkGraphProjection.metadata_json["layer"].as_string(), "world")
            == current_graph_layer().value
        )
        .order_by(
            col(NetworkGraphProjection.updated_at).desc(),
            col(NetworkGraphProjection.id).desc(),
        )
        .limit(1)
    )
    if tenant_id is None:
        stmt = stmt.where(col(NetworkGraphProjection.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(NetworkGraphProjection.tenant_id) == tenant_id)
    stmt = stmt.where(owned_by_clause(NetworkGraphProjection, project_branch_id))
    return session.exec(stmt).one_or_none()


def invalidate_network_graph_projection_cache(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> int:
    """Mark the checked-out scope's graph projections stale while keeping the last graph readable.

    Entity resolution merges can retire nodes and rebase relationships outside
    the normal ontology materialization path. The persisted network projection
    is a read model; after canonical graph edits it must advertise stale
    freshness immediately without creating a no-graph gap while the worker
    publishes the replacement projection.
    """

    return _invalidate(
        session,
        project_id=project_id,
        tenant_id=tenant_id,
        owner=current_project_branch_id(),
    )


def invalidate_main_network_graph_projections(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> int:
    """Mark Main's graph projections of every layer stale, whatever the ambient scope.

    A layered merge runs in its branch's scope, but what it changes is Main:
    rows join Main by membership without moving their clocks, working copies
    leave for the residual branch, and the branch's own projection may be
    promoted to Main carrying the working copies it was built from. None of
    that is a change since a projection's input watermark, so only a full
    rebuild can show it.
    """

    return _invalidate(session, project_id=project_id, tenant_id=tenant_id, owner=None)


def _invalidate(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    owner: uuid.UUID | None,
) -> int:
    """Make the next build of each of ``owner``'s projections a full rebuild.

    The marker alone is what freshness reads; the materializer reuses rows
    only while ``graph_signature`` matches and seeds an incremental refresh
    from ``inputs_as_of``, so the signature is replaced with one no source
    produces and the watermark is dropped. The replacement is unique per
    invalidation because cached binary artifacts are keyed on it.
    """

    for layer in GraphLayer:
        # Builds of each layer hold their own lock; a build that is running
        # finishes before the projection it publishes is marked stale.
        with graph_layer_scope(layer):
            lock_network_graph_projection(session, project_id=project_id, tenant_id=tenant_id)
    projections = session.exec(
        select(NetworkGraphProjection).where(
            col(NetworkGraphProjection.id).in_(
                _projection_id_select(project_id=project_id, tenant_id=tenant_id, owner=owner)
            )
        )
    ).all()
    invalidated_at = datetime.now(timezone.utc).isoformat()
    for projection in projections:
        metadata = dict(projection.metadata_json or {})
        metadata["active_entity_graph_revision_id"] = "__invalidated__"
        metadata["network_projection_invalidated_at"] = invalidated_at
        metadata.pop(INPUTS_AS_OF_KEY, None)
        projection.metadata_json = metadata
        projection.graph_signature = f"{_INVALIDATED_SIGNATURE_PREFIX}{uuid.uuid4().hex}"
        session.add(projection)
    return len(projections)


def lock_network_graph_projection(
    session: Session,
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
) -> None:
    lock_key = f"network_graph_projection:{tenant_id or ''}:{project_id}"
    if current_graph_layer().value != "world":
        lock_key += f":{current_graph_layer().value}"
    session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:lock_key, 0))"),
        {"lock_key": lock_key},
    )


def _projection_id_select(
    *,
    project_id: uuid.UUID,
    tenant_id: uuid.UUID | None,
    owner: uuid.UUID | None,
):
    stmt = select(NetworkGraphProjection.id).where(
        col(NetworkGraphProjection.project_id) == project_id
    )
    if tenant_id is None:
        stmt = stmt.where(col(NetworkGraphProjection.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(NetworkGraphProjection.tenant_id) == tenant_id)
    return stmt.where(owned_by_clause(NetworkGraphProjection, owner))


def projection_meta(
    projection: NetworkGraphProjection | None,
    *,
    status: str,
    current_signature: str | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {"status": status}
    if current_signature is not None:
        payload["current_signature"] = current_signature
    if projection is None:
        return payload
    # NO COUNTS HERE. This block identifies a projection and says how fresh it is;
    # it is emitted beside payloads whose own counts are gated per caller, and the
    # projection row's figures are not. A caller who reads a gated node_count of 2
    # next to a raw one of 3 has learned that one entity is hidden from them, and
    # the per-type version of the same gap says which type it is. That is the
    # subtraction oracle the aggregate gating exists to close, so the raw figures
    # cannot travel in the same response.
    payload.update(
        {
            "id": str(projection.id),
            "signature": projection.graph_signature,
            "layout_algorithm": projection.layout_algorithm,
            "updated_at": projection.updated_at.isoformat(),
            "active_entity_graph_revision_id": (projection.metadata_json or {}).get(
                "active_entity_graph_revision_id"
            ),
            "source_revision_manifest_id": (projection.metadata_json or {}).get(
                "source_revision_manifest_id"
            ),
        }
    )
    return payload


__all__ = [
    "invalidate_main_network_graph_projections",
    "invalidate_network_graph_projection_cache",
    "lock_network_graph_projection",
    "load_network_graph_projection",
    "projection_meta",
]
