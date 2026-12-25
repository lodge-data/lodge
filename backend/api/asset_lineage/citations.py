"""Service helpers behind the asset lineage API routes."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

import sqlalchemy as sa
from fastapi import HTTPException, status
from sqlmodel import Session, col, or_, select

from backend.api.asset_lineage.schemas import (
    CitationCorrectionCreate,
    CitationCorrectionOut,
    CitationOut,
    CitationsResponse,
)
from backend.api.asset_lineage_graph.names import load_asset_names
from backend.api.deps import (
    ProjectPolicyOperation,
    get_or_404,
    get_session,
    parse_actor,
    verify_asset_capability,
    verify_project_export_controls,
    verify_project_irb_active,
)
from backend.core.auth.base import AuthUser
from backend.core.ontology.branch_scope import branch_scope_clause
from backend.models.assets.edges import AssetEdge
from backend.models.file_asset import FileAsset
from backend.models.projects.projects import Project
from backend.modules.assets import AssetKind, model_for
from backend.modules.document_citations.access import readable_quote_documents
from backend.modules.lineage import (
    accessible_project_ids,
    load_project_ids,
    record_correction,
    visible_asset_refs,
)
from backend.modules.lineage.registry import citation_edge_type_names


@dataclass
class ResolvedCitationEdge:
    """A citation edge with its direction and other endpoint resolved."""

    edge: AssetEdge
    is_incoming: bool
    other_kind: AssetKind
    other_id: uuid.UUID


def run_asset_citations_query(
    *,
    kind: AssetKind,
    asset_id: uuid.UUID,
    direction: str | None,
    emitter_kind: str | None,
    limit: int,
    offset: int,
    user: AuthUser,
    project_id: uuid.UUID | None = None,
) -> CitationsResponse:
    with get_session() as session:
        asset = get_or_404(session, model_for(kind), asset_id, "Asset not found")
        if project_id is not None and asset.project_id != project_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Asset not found")
        authz = verify_asset_capability(
            session,
            project_id=asset.project_id,
            asset_kind=kind,
            asset_id=asset_id,
            user=user,
            required_capability="asset.read.metadata",
        )
        project = get_or_404(session, Project, authz.project_id, "Asset not found")
        verify_project_export_controls(
            session,
            asset.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_READ_METADATA,
        )

        citation_types = citation_edge_type_names(session, tenant_id=project.tenant_id)
        if not citation_types:
            return CitationsResponse(
                asset_kind=kind,
                asset_id=asset_id,
                citations=[],
                limit=limit,
                offset=offset,
            )

        endpoint_ids = {asset_id}
        if kind == AssetKind.ENTITY:
            from backend.modules.ontology.read_model_entities import (
                active_component_entity_ids,
            )

            endpoint_ids.update(
                active_component_entity_ids(
                    session,
                    tenant_id=asset.tenant_id,
                    project_id=asset.project_id,
                    project_branch_id=asset.project_branch_id,
                    entity_id=asset_id,
                )
            )
        tenant_predicate = (
            col(AssetEdge.tenant_id).is_(None)
            if project.tenant_id is None
            else col(AssetEdge.tenant_id) == project.tenant_id
        )
        incoming_filter = (col(AssetEdge.downstream_kind) == kind.value) & (
            col(AssetEdge.downstream_id).in_(endpoint_ids)
        )
        outgoing_filter = (col(AssetEdge.upstream_kind) == kind.value) & (
            col(AssetEdge.upstream_id).in_(endpoint_ids)
        )
        endpoint_filter: sa.ColumnElement[bool]
        if direction == "incoming":
            endpoint_filter = incoming_filter
        elif direction == "outgoing":
            endpoint_filter = outgoing_filter
        else:
            endpoint_filter = or_(outgoing_filter, incoming_filter)

        stmt = (
            select(AssetEdge)
            .where(
                endpoint_filter,
                col(AssetEdge.edge_type).in_(list(citation_types)),
                tenant_predicate,
            )
            .order_by(col(AssetEdge.created_at).desc(), col(AssetEdge.id).desc())
        )
        if emitter_kind is not None:
            stmt = stmt.where(col(AssetEdge.emitter_kind) == emitter_kind)
        # Audience filtering happens before the caller's offset and limit. Scan
        # ordered edge chunks until we have enough visible rows; applying the DB
        # page first would silently shorten pages and produce a false has_more.
        target_count = offset + limit + 1
        scan_offset = 0
        scan_size = min(500, max(100, target_count))
        visible_edges: list[tuple[ResolvedCitationEdge, bool]] = []
        while len(visible_edges) < target_count:
            edges = list(session.scalars(stmt.offset(scan_offset).limit(scan_size)).all())
            if not edges:
                break
            scan_offset += len(edges)
            resolved: list[ResolvedCitationEdge] = []
            for edge in edges:
                try:
                    up_kind = AssetKind(edge.upstream_kind)
                    down_kind = AssetKind(edge.downstream_kind)
                except ValueError:
                    continue
                is_incoming = edge.downstream_id in endpoint_ids and down_kind == kind
                resolved.append(
                    ResolvedCitationEdge(
                        edge=edge,
                        is_incoming=is_incoming,
                        other_kind=up_kind if is_incoming else down_kind,
                        other_id=edge.upstream_id if is_incoming else edge.downstream_id,
                    )
                )
            other_refs = [(row.other_kind, row.other_id) for row in resolved]
            project_map = load_project_ids(session, other_refs)
            other_pids = {
                pid for pid in project_map.values() if pid is not None and pid != project.id
            }
            visible_projects = accessible_project_ids(session, other_pids, user)
            visible_projects.add(project.id)
            accessible_ref_set = visible_asset_refs(
                session,
                refs=other_refs,
                project_map=project_map,
                visible_project_ids=visible_projects,
                user=user,
            )
            for row in resolved:
                ref = (row.other_kind, row.other_id)
                accessible = ref in accessible_ref_set
                if project_map.get(ref) in visible_projects and not accessible:
                    continue
                visible_edges.append((row, accessible))
            if len(edges) < scan_size:
                break

        has_more = len(visible_edges) > offset + limit
        page = visible_edges[offset : offset + limit]
        resolved = [row for row, _accessible in page]
        accessible_ref_set = {
            (row.other_kind, row.other_id) for row, accessible in page if accessible
        }
        accessible_refs = list(accessible_ref_set)
        accessible_ref_set = set(accessible_refs)
        names = load_asset_names(session, accessible_refs)
        accessible_file_ids = {
            other_id for other_kind, other_id in accessible_refs if other_kind == AssetKind.FILE
        }
        file_metadata = {
            file_asset.id: {
                "content_type": file_asset.content_type,
                "content_hash": file_asset.content_hash,
                "operational_media": (file_asset.extra_metadata or {}).get("operational_media"),
            }
            for file_asset in session.exec(
                select(FileAsset).where(
                    col(FileAsset.id).in_(accessible_file_ids),
                    col(FileAsset.project_id) == project.id,
                    col(FileAsset.deleted_at).is_(None),
                    branch_scope_clause(FileAsset),
                )
            ).all()
        }

        quotes = _readable_quotes(session, resolved, accessible_ref_set, project, user)
        out: list[CitationOut] = []
        for resolved_edge in resolved:
            metadata = resolved_edge.edge.edge_metadata or {}
            accessible = (resolved_edge.other_kind, resolved_edge.other_id) in accessible_ref_set
            out.append(
                CitationOut(
                    edge_id=resolved_edge.edge.id,
                    direction="incoming" if resolved_edge.is_incoming else "outgoing",
                    other_kind=resolved_edge.other_kind,
                    other_id=resolved_edge.other_id,
                    other_name=names.get((resolved_edge.other_kind, resolved_edge.other_id))
                    if accessible
                    else None,
                    other_metadata=file_metadata.get(resolved_edge.other_id)
                    if accessible and resolved_edge.other_kind == AssetKind.FILE
                    else None,
                    accessible=accessible,
                    edge_type=resolved_edge.edge.edge_type,
                    locator=resolved_edge.edge.locator,
                    target_locator=metadata.get("target_locator"),
                    **quotes.get(resolved_edge.edge.id, {}),
                    emitter_kind=resolved_edge.edge.emitter_kind,
                    model_id=resolved_edge.edge.model_id,
                    conversation_id=resolved_edge.edge.conversation_id,
                    created_by=resolved_edge.edge.created_by,
                )
            )

        return CitationsResponse(
            asset_kind=kind,
            asset_id=asset_id,
            citations=out,
            limit=limit,
            offset=offset,
            has_more=has_more,
        )


def _readable_quotes(
    session: Session,
    resolved: list[ResolvedCitationEdge],
    accessible_refs: set[tuple[AssetKind, uuid.UUID]],
    project: Project,
    user: AuthUser,
) -> dict[uuid.UUID, dict[str, Any]]:
    """``quote`` / ``quote_withheld`` for each edge carrying a cited document passage.

    The quote is document text, so it is shown only to a caller who may read
    that document's content; others see that a quote exists.
    """

    quoted: dict[uuid.UUID, tuple[uuid.UUID, str]] = {}
    for row in resolved:
        quote = (row.edge.edge_metadata or {}).get("quote")
        if isinstance(quote, str) and row.other_kind == AssetKind.DOCUMENT:
            quoted[row.edge.id] = (row.other_id, quote)
    readable = readable_quote_documents(
        session,
        (
            document_id
            for document_id, _quote in quoted.values()
            if (AssetKind.DOCUMENT, document_id) in accessible_refs
        ),
        tenant_id=project.tenant_id,
        principal=user,
    )
    return {
        edge_id: {
            "quote": quote if document_id in readable else None,
            "quote_withheld": document_id not in readable,
        }
        for edge_id, (document_id, quote) in quoted.items()
    }


def record_citation_correction(
    *,
    edge_id: uuid.UUID,
    payload: CitationCorrectionCreate,
    user: AuthUser,
) -> CitationCorrectionOut:
    with get_session() as session:
        edge = get_or_404(session, AssetEdge, edge_id, "Edge not found")
        try:
            downstream_kind = AssetKind(edge.downstream_kind)
        except ValueError:
            raise HTTPException(
                status_code=status.HTTP_404_NOT_FOUND,
                detail="Edge points at a deprecated asset kind",
            )
        downstream_asset = get_or_404(
            session,
            model_for(downstream_kind),
            edge.downstream_id,
            "Edge's downstream asset is missing",
        )
        verify_asset_capability(
            session,
            project_id=downstream_asset.project_id,
            asset_kind=downstream_kind,
            asset_id=downstream_asset.id,
            user=user,
            required_capability="asset.write.content",
            detail="Edge not found",
        )
        verify_project_irb_active(
            session,
            downstream_asset.project_id,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )
        verify_project_export_controls(
            session,
            downstream_asset.project_id,
            user,
            operation=ProjectPolicyOperation.ASSET_WRITE_CONTENT,
        )

        correction = record_correction(
            session,
            edge=edge,
            note=payload.note,
            user_id=parse_actor(user),
        )
        session.commit()
        return CitationCorrectionOut(
            id=correction.id,
            edge_id=correction.edge_id,
            note=correction.note,
            created_by=correction.created_by,
        )
