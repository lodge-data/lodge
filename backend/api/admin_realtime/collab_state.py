"""Admin realtime collaboration state audit and repair routes."""

from __future__ import annotations

import uuid
from typing import cast

from fastapi import APIRouter, Depends, status
from sqlmodel import Session, col, select

from backend.api.admin_realtime.schemas import (
    CollabStateAuditResponse,
    CollabStateIssue,
    CollabStateRepairRequest,
    CollabStateRepairResponse,
)
from backend.api.auth.tenant_capabilities import require_tenant_capability
from backend.api.deps import get_session
from backend.core.auth.base import AuthUser
from backend.core.middleware.tenant_context import apply_tenant_filter
from backend.core.ops.audit_log import record_event
from backend.models.documents.collab_documents import CollabDocument
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind
from backend.modules.assets.registry import get_kind, model_for

router = APIRouter()

_EMPTY_YDOC_UPDATE = b"\x00\x00"
_TEXT_DOC_KEYS = frozenset({"body", "source_code"})
_TEXT_ASSET_KINDS = frozenset(
    {
        AssetKind.DOCUMENT_WORKSPACE.value,
        AssetKind.TRANSFORM.value,
    }
)


def _empty_ydoc_with_text_statement():
    # Tenant-scoped admins only audit/repair their own tenant's collab
    # docs; a system admin (no ambient tenant) spans every tenant.
    return apply_tenant_filter(
        select(CollabDocument)
        .where(col(CollabDocument.asset_kind).in_(_TEXT_ASSET_KINDS))
        .where(col(CollabDocument.doc_key).in_(_TEXT_DOC_KEYS))
        .where(CollabDocument.materialized_text != "")
        .where(CollabDocument.ydoc_state == _EMPTY_YDOC_UPDATE)
        .order_by(CollabDocument.updated_at.desc()),
        CollabDocument,
    )


def _asset_display_names(
    session: Session,
    collabs: list[CollabDocument],
) -> dict[tuple[str, uuid.UUID], str]:
    names: dict[tuple[str, uuid.UUID], str] = {}
    refs_by_kind: dict[str, set[uuid.UUID]] = {}
    for collab in collabs:
        refs_by_kind.setdefault(collab.asset_kind, set()).add(collab.asset_id)

    for asset_kind, asset_ids in refs_by_kind.items():
        try:
            info = get_kind(asset_kind)
            model = model_for(asset_kind)
            name_col = getattr(model, info.name_column)
            id_col = getattr(model, "id")
        except (AttributeError, ValueError):
            continue
        rows = session.exec(select(id_col, name_col).where(col(id_col).in_(asset_ids))).all()
        for asset_id, name in rows:
            if name:
                names[(asset_kind, asset_id)] = str(name)
    return names


def _issue_from_collab(
    collab: CollabDocument,
    *,
    project_name: str | None,
    asset_display_name: str | None,
) -> CollabStateIssue:
    return CollabStateIssue(
        collab_document_id=collab.id,
        project_id=collab.project_id,
        project_name=project_name,
        asset_kind=collab.asset_kind,
        asset_id=collab.asset_id,
        asset_display_name=asset_display_name,
        doc_key=collab.doc_key,
        hocuspocus_name=collab.hocuspocus_name,
        materialized_text_length=len(collab.materialized_text or ""),
        ydoc_state_bytes=len(collab.ydoc_state or b""),
        last_persisted_at=collab.last_persisted_at,
        updated_at=collab.updated_at,
    )


@router.get(
    "/collab-state/audit",
    response_model=CollabStateAuditResponse,
    status_code=status.HTTP_200_OK,
)
def audit_collab_state(
    _admin: AuthUser = Depends(
        require_tenant_capability("tenant.realtime.manage", read_tenant_records=True)
    ),
) -> CollabStateAuditResponse:
    """Find text-backed collab docs with empty Yjs state and persisted text."""
    with get_session() as session:
        issues = session.scalars(_empty_ydoc_with_text_statement()).all()
        project_names: dict[uuid.UUID, str] = {}
        if issues:
            project_names = {
                project_id: project_name
                for project_id, project_name in cast(
                    list[tuple[uuid.UUID, str]],
                    session.exec(
                        select(Project.id, Project.name).where(
                            col(Project.id).in_({issue.project_id for issue in issues})
                        )
                    ).all(),
                )
            }
        asset_names = _asset_display_names(session, list(issues))
        return CollabStateAuditResponse(
            issue_type="empty_ydoc_state_with_materialized_text",
            total=len(issues),
            issues=[
                _issue_from_collab(
                    collab,
                    project_name=project_names.get(collab.project_id),
                    asset_display_name=asset_names.get((collab.asset_kind, collab.asset_id)),
                )
                for collab in issues
            ],
        )


@router.post(
    "/collab-state/repair-empty-ydoc",
    response_model=CollabStateRepairResponse,
    status_code=status.HTTP_200_OK,
)
def repair_empty_ydoc_state(
    body: CollabStateRepairRequest,
    admin: AuthUser = Depends(
        require_tenant_capability("tenant.realtime.manage", read_tenant_records=True)
    ),
) -> CollabStateRepairResponse:
    """Clear empty Yjs state for explicit rows so realtime load reseeds text."""
    requested = set(body.collab_document_ids)
    with get_session() as session:
        issues = session.scalars(
            _empty_ydoc_with_text_statement().where(col(CollabDocument.id).in_(requested))
        ).all()
        issue_ids = {collab.id for collab in issues}
        skipped = sorted(requested - issue_ids, key=str)
        repaired = sorted(issue_ids, key=str)

        if not body.dry_run:
            for collab in issues:
                collab.ydoc_state = None
                session.add(collab)
            session.commit()
            record_event(
                session=session,
                event_type="admin.realtime.collab_state.repair_empty_ydoc",
                actor=admin,
                target_type="collab_document",
                target_id="batch",
                details={
                    "repaired_count": len(repaired),
                    "skipped_count": len(skipped),
                    "repaired_ids": [str(value) for value in repaired[:50]],
                },
            )
            session.commit()

        return CollabStateRepairResponse(
            dry_run=body.dry_run,
            repaired=repaired,
            skipped=skipped,
        )
