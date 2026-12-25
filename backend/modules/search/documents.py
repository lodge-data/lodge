"""Document builder for the OpenSearch index.

Given ``(kind, asset_id)``, load the row from its SQLModel table,
join the polymorphic ``asset_tags`` + ``asset_glossary_terms``
tables, and normalize the result into a dict matching the index
mapping. Nothing in here touches OpenSearch directly — the indexer
layer (``indexer.py``) composes this builder with the client calls.

Returns ``None`` when the asset row is missing (deleted between
the time the event was emitted and the time the indexer got to
it). Callers treat ``None`` as "delete from index" — the event
dispatcher uses the same missing-asset-means-skip pattern.
"""

from __future__ import annotations

import uuid
from typing import Any, Optional

from sqlmodel import Session, col, select

from backend.core.project_branches.namespace import current_project_branch_namespace
from backend.models.assets.glossary_terms import AssetGlossaryTerm
from backend.models.assets.tags import AssetTag
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.modules.assets import AssetKind, get_kind
from backend.modules.quality import quality_status_for_assets


def _load_asset_row(session: Session, kind: AssetKind, asset_id: uuid.UUID) -> Optional[Any]:
    model = get_kind(kind).model_loader()
    return session.get(model, asset_id)


def _tag_labels(session: Session, kind: AssetKind, asset_id: uuid.UUID) -> list[str]:
    stmt = (
        select(AssetTag.label)
        .where(col(AssetTag.asset_kind) == kind.value)
        .where(col(AssetTag.asset_id) == asset_id)
    )
    # Deduplicated server-side to avoid two labels that only differ by
    # trailing whitespace landing as separate index terms — the CRUD
    # layer enforces uniqueness on (project, kind, id, label) so this
    # is defence-in-depth only.
    return sorted(set(session.scalars(stmt).all()))


def _glossary_term_ids(session: Session, kind: AssetKind, asset_id: uuid.UUID) -> list[str]:
    # Return the term display strings so the facet sidebar and
    # palette work on human-readable labels, not opaque UUIDs. The
    # JOIN avoids a second round trip.
    stmt = (
        select(GlossaryTerm.term)
        .join(AssetGlossaryTerm, col(AssetGlossaryTerm.term_id) == col(GlossaryTerm.id))
        .where(col(AssetGlossaryTerm.asset_kind) == kind.value)
        .where(col(AssetGlossaryTerm.asset_id) == asset_id)
    )
    return sorted(set(session.scalars(stmt).all()))


def build_document(
    session: Session,
    kind: AssetKind,
    asset_id: uuid.UUID,
) -> Optional[dict[str, Any]]:
    """Compose the OpenSearch doc for one asset, or ``None`` when the
    row is missing."""
    info = get_kind(kind)
    row = _load_asset_row(session, kind, asset_id)
    if row is None:
        return None

    # Archived rows stay indexed with ``archived_at`` populated so
    # restore() does not require a full reindex before the user can
    # find the asset again with include_archived=true.
    name = getattr(row, info.name_column, None) or ""
    description = getattr(row, "description", "") or ""
    owner_id = None
    if info.owner_column is not None:
        owner_val = getattr(row, info.owner_column, None)
        # ``owner_column`` on publications points at ``published_by``
        # which is a UUID; other kinds may not have one at all.
        owner_id = str(owner_val) if owner_val is not None else None

    tenant_id = getattr(row, "tenant_id", None)
    project_id = getattr(row, "project_id", None)
    updated_at = getattr(row, "updated_at", None)
    archived_at = getattr(row, "archived_at", None)
    quality_status = quality_status_for_assets(
        session,
        [(kind.value, asset_id)],
        tenant_id=tenant_id,
    ).get((kind.value, asset_id))

    # Full text body — currently only emitted for document workspaces.
    # Other kinds skip this field, which OpenSearch tolerates because
    # `body_text` is declared `text` in the strict mapping (a missing
    # text field is fine; a wrong-type value would be rejected). Adding
    # more kinds here is the natural extension point for future
    # publication and document body indexing.
    body_text = ""
    if kind == AssetKind.DOCUMENT_WORKSPACE:
        body_text = getattr(row, "materialized_text", None) or ""

    return {
        "id": str(asset_id),
        "branch_namespace": current_project_branch_namespace(),
        "tenant_id": str(tenant_id) if tenant_id is not None else None,
        "project_id": str(project_id) if project_id is not None else None,
        "owner_id": owner_id,
        "kind": kind.value,
        "name": name,
        "description": description,
        "body_text": body_text,
        "tags": _tag_labels(session, kind, asset_id),
        "glossary_terms": _glossary_term_ids(session, kind, asset_id),
        "quality_status": quality_status.value if quality_status is not None else "no_rules",
        "updated_at": updated_at.isoformat() if updated_at is not None else None,
        "archived_at": archived_at.isoformat() if archived_at is not None else None,
    }


__all__ = ["build_document"]
