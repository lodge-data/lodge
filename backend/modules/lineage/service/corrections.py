"""Lineage correction write helpers."""

from __future__ import annotations

import uuid
from typing import Optional

from sqlmodel import Session

from backend.core.ontology.branch_visibility import owner_of
from backend.models.assets.edge_corrections import AssetEdgeCorrection
from backend.models.assets.edges import AssetEdge


def record_correction(
    session: Session,
    *,
    edge: AssetEdge,
    note: Optional[str],
    user_id: Optional[uuid.UUID],
) -> AssetEdgeCorrection:
    """Snapshot the current edge state into an ``asset_edge_corrections``
    row.

    Records a user's "this citation is wrong" attestation as an
    append-only audit row. The current downstream + locator values
    on ``edge`` go into ``previous_*`` columns so a future admin /
    follow-up flow can mine the disagreement signal (agent claimed
    X, user said Y) without overwriting the edge in place — that
    keeps the original agent emission available as training data.

    This v1 only snapshots; the edge itself stays unchanged.
    Locator-edit / source-replace UX lands in a follow-up that owns
    the per-kind correction shape; this helper is the
    flag-as-disagreement contract that the inline UI calls into.

    The correction inherits the edge's ``tenant_id`` so the audit
    log scopes the same way the edge does — admin tooling can
    filter ``asset_edge_corrections`` by tenant the same way it
    filters ``asset_edges``.
    """
    correction = AssetEdgeCorrection(
        edge_id=edge.id,
        tenant_id=edge.tenant_id,
        project_id=_edge_project_id(session, edge),
        project_branch_id=owner_of(edge, session),
        previous_downstream_kind=edge.downstream_kind,
        previous_downstream_id=edge.downstream_id,
        previous_locator=edge.locator,
        created_by=user_id,
        note=note,
    )
    session.add(correction)
    session.flush()
    session.refresh(correction)
    return correction


def _edge_project_id(session: Session, edge: AssetEdge) -> uuid.UUID:
    from backend.modules.assets import AssetKind, model_for

    model = model_for(AssetKind(edge.downstream_kind))
    asset = session.get(model, edge.downstream_id)
    project_id = getattr(asset, "project_id", None) if asset is not None else None
    if project_id is None:
        raise ValueError("lineage correction edge has no project-scoped downstream asset")
    return project_id


__all__ = ["record_correction"]
