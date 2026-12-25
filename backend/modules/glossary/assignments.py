"""Term-to-asset assignment helpers.

``attach_term`` is idempotent via ON CONFLICT DO NOTHING — repeated
calls from a bulk-import flow or a noisy UI never duplicate rows.
``detach_term`` returns True when a row went away so callers can
skip unnecessary commits.
"""

from __future__ import annotations

import uuid
from typing import Optional

from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlmodel import Session, col, select

from backend.core.ontology.branch_scope import (
    branch_scope_clause,
    current_project_branch_id,
    visible_scoped_row_or_none,
)
from backend.models.assets.glossary_terms import AssetGlossaryTerm
from backend.models.knowledge.glossary_terms import GlossaryTerm
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for
from backend.modules.assets.entity_merge_targets import answering_asset_ids

_DEDUP_KEYS = ["tenant_id", "asset_kind", "asset_id", "term_id", "project_branch_id"]


class GlossaryAssetNotFoundError(ValueError):
    """Raised when a tenant-scoped assignment points outside the asset scope."""


def _tenant_id_for_asset(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
) -> uuid.UUID | None:
    model = model_for(asset_kind)
    asset = visible_scoped_row_or_none(session, model, asset_id)
    if asset is None:
        raise GlossaryAssetNotFoundError("Asset not found")
    direct_tenant_id = getattr(asset, "tenant_id", None)
    if direct_tenant_id is not None:
        return direct_tenant_id
    project_id = getattr(asset, "project_id", None)
    if project_id is None:
        return None
    project = session.get(Project, project_id)
    if project is None:
        raise GlossaryAssetNotFoundError("Asset not found")
    return project.tenant_id


def attach_term(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    term_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> AssetGlossaryTerm:
    """Idempotent attach. Returns the persisted row (whether it was
    inserted this call or already existed)."""
    asset_tenant_id = _tenant_id_for_asset(session, asset_kind=asset_kind, asset_id=asset_id)
    if tenant_id is None:
        tenant_id = asset_tenant_id
    elif asset_tenant_id is not None and asset_tenant_id != tenant_id:
        raise GlossaryAssetNotFoundError("Asset not found")
    term = visible_scoped_row_or_none(session, GlossaryTerm, term_id)
    if term is None or term.tenant_id != tenant_id:
        raise GlossaryAssetNotFoundError("Term not found")
    values = {
        "id": uuid.uuid4(),
        "tenant_id": tenant_id,
        "project_branch_id": current_project_branch_id(),
        "asset_kind": asset_kind.value,
        "asset_id": asset_id,
        "term_id": term_id,
    }
    insert_stmt = pg_insert(AssetGlossaryTerm).values(**values)
    # ON CONFLICT DO UPDATE with the term_id set to itself so the
    # RETURNING clause always hands back the winning row (same
    # pattern as record_edge).
    upsert_stmt = insert_stmt.on_conflict_do_update(
        index_elements=_DEDUP_KEYS,
        set_={"term_id": insert_stmt.excluded.term_id},
    ).returning(AssetGlossaryTerm)
    row = session.scalars(upsert_stmt).one()
    session.refresh(row)
    return row


def detach_term(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    term_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> bool:
    """Remove the assignment. Returns True if a row was deleted.

    A term shown on an entity from a duplicate merged into it is removed
    from that duplicate too, so it does not reappear on the entity.
    """
    answering = answering_asset_ids(session, asset_kind=asset_kind, asset_id=asset_id)
    stmt = (
        select(AssetGlossaryTerm)
        .where(col(AssetGlossaryTerm.asset_kind) == asset_kind.value)
        .where(col(AssetGlossaryTerm.asset_id).in_(answering))
        .where(col(AssetGlossaryTerm.term_id) == term_id)
        .where(branch_scope_clause(AssetGlossaryTerm))
    )
    if tenant_id is None:
        stmt = stmt.where(col(AssetGlossaryTerm.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetGlossaryTerm.tenant_id) == tenant_id)
    rows = session.scalars(stmt).all()
    if not rows:
        return False
    for row in rows:
        session.delete(row)
    session.flush()
    return True


def terms_for_asset(
    session: Session,
    *,
    asset_kind: AssetKind,
    asset_id: uuid.UUID,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[GlossaryTerm]:
    """Every term attached to one asset, alphabetical.

    An entity also carries the terms attached to the duplicates merged into
    it (each term once), so a merge never hides a term assigned to the
    duplicate. Attach and detach act on the id they are given.
    """
    asset_ids = answering_asset_ids(session, asset_kind=asset_kind, asset_id=asset_id)
    stmt = (
        select(GlossaryTerm)
        .join(
            AssetGlossaryTerm,
            col(GlossaryTerm.id) == col(AssetGlossaryTerm.term_id),
        )
        .where(col(AssetGlossaryTerm.asset_kind) == asset_kind.value)
        .where(col(AssetGlossaryTerm.asset_id).in_(asset_ids))
        .where(branch_scope_clause(AssetGlossaryTerm))
        .order_by(col(GlossaryTerm.term).asc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(AssetGlossaryTerm.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetGlossaryTerm.tenant_id) == tenant_id)
    terms = list(session.scalars(stmt).all())
    if len(asset_ids) == 1:
        return terms
    return list({term.id: term for term in terms}.values())


def assets_for_term(
    session: Session,
    term_id: uuid.UUID,
    *,
    tenant_id: Optional[uuid.UUID] = None,
) -> list[AssetGlossaryTerm]:
    """Every asset carrying one term. Returns the link rows — the
    caller hydrates via the per-kind workspace query."""
    stmt = (
        select(AssetGlossaryTerm)
        .where(col(AssetGlossaryTerm.term_id) == term_id)
        .where(branch_scope_clause(AssetGlossaryTerm))
        .order_by(col(AssetGlossaryTerm.created_at).desc())
    )
    if tenant_id is None:
        stmt = stmt.where(col(AssetGlossaryTerm.tenant_id).is_(None))
    else:
        stmt = stmt.where(col(AssetGlossaryTerm.tenant_id) == tenant_id)
    return list(session.scalars(stmt).all())
