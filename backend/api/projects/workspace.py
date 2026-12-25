"""Project workspace API — unified listing of every asset in a project.

The browser's "Workspace" view calls this endpoint to get one
paginated, sortable, filterable list covering every asset kind. The
response shape pairs the rows with per-kind facet counts so the filter
bar renders without a second round-trip.
"""

from __future__ import annotations

import uuid
from typing import Optional

import sqlalchemy as sa
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlmodel import Session, col, select

from backend.api.auth import get_current_user
from backend.api.deps import (
    ProjectPolicyOperation,
    get_session,
    verify_project_capability,
    verify_project_export_controls,
)
from backend.core.auth.base import AuthUser
from backend.models.pipelines import (
    ManagedPipelineDefinition,
    ManagedPipelineRun,
    ManagedPipelineRunNode,
    ManagedPipelineRunStatus,
    ManagedPipelineTrigger,
)
from backend.models.projects.projects import Project
from backend.modules.assets import (
    AssetDescriptor,
    AssetKind,
    AssetLiveAttachment,
    Freshness,
    QSearchResolution,
    SortDirection,
    SortField,
    count_project_assets,
    gallery_visible_kinds,
    kind_facet_counts,
    list_project_assets,
    resolve_q_search_refs,
    tag_facet_counts,
)
from backend.modules.ontology.entity_types import entity_type_mark, list_type_definitions

router = APIRouter(prefix="/projects/{project_id}/workspace", tags=["workspace"])


class WorkspaceFacet(BaseModel):
    kind: AssetKind
    display_name: str
    display_plural: str
    icon: str
    count: int


class TagFacet(BaseModel):
    label: str
    count: int


class WorkspaceResponse(BaseModel):
    """Response payload for ``GET /projects/{project_id}/workspace``."""

    project_id: uuid.UUID
    total: int
    total_exact: bool = True
    limit: int
    offset: int
    assets: list[AssetDescriptor]
    facets: list[WorkspaceFacet]
    tag_facets: list[TagFacet]
    search_degraded: bool = False
    search_warning: str | None = None


def _load_project_or_403(session: Session, project_id: uuid.UUID, user: AuthUser):
    project = session.scalars(select(Project).where(Project.id == project_id)).one_or_none()
    if project is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    # Tenant isolation: return 404 (anti-enumeration) when tenant doesn't match.
    # Sysadmins (user.tenant_id=None) bypass this check.
    if (
        user.tenant_id is not None
        and project.tenant_id is not None
        and project.tenant_id != user.tenant_id
    ):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Project not found")

    authz = verify_project_capability(
        session,
        project_id,
        user,
        required_capability="project.read",
        detail="Not authorized for this project",
    )
    verify_project_export_controls(
        session,
        project_id,
        user=user,
        operation=ProjectPolicyOperation.ASSET_READ_METADATA,
    )
    return project, authz


@router.get("", response_model=WorkspaceResponse)
def get_project_workspace(
    project_id: uuid.UUID,
    kind: Optional[list[AssetKind]] = Query(default=None),
    owner_id: Optional[uuid.UUID] = Query(default=None),
    freshness: Optional[Freshness] = Query(default=None),
    quality_status: Optional[list[str]] = Query(default=None),
    tag: Optional[list[str]] = Query(default=None),
    q: Optional[str] = Query(default=None, max_length=200),
    include_archived: bool = Query(default=False),
    sort: SortField = Query(default=SortField.UPDATED_AT),
    direction: SortDirection = Query(default=SortDirection.DESC),
    limit: int = Query(default=50, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    include_total: bool = Query(default=True),
    include_facets: bool = Query(default=True),
    include_tag_facets: bool = Query(default=True),
    include_asset_details: bool = Query(default=True),
    include_avatars: bool = Query(default=False),
    include_thumbnails: bool = Query(default=True),
    include_live: bool = Query(default=True),
    live_only: bool = Query(default=False),
    tag_facet_limit: int = Query(default=100, ge=1, le=500),
    entity_type: Optional[list[str]] = Query(default=None),
    prop: Optional[list[str]] = Query(default=None),
    show_all_strata: bool = Query(default=False),
    user: AuthUser = Depends(get_current_user),
) -> WorkspaceResponse:
    with get_session() as session:
        project, _authz = _load_project_or_403(session, project_id, user)

        entity_property_filters = None
        if prop:
            from backend.modules.ontology.property_filters import (
                parse_property_filters,
            )

            try:
                entity_property_filters = parse_property_filters(prop)
            except ValueError as exc:
                raise HTTPException(status_code=422, detail=str(exc)) from exc

        # Resolve OpenSearch refs once and reuse across list/count/tag —
        # otherwise a single workspace request hits OpenSearch three
        # times for the same query. ``None`` is the unresolved sentinel
        # the helpers fall back from when ``q`` is empty too.
        q_refs = resolve_q_search_refs(project_id, q, kinds=kind)
        facet_q_refs = (
            q_refs if not include_facets or kind is None else resolve_q_search_refs(project_id, q)
        )
        degraded_resolutions = [
            item
            for item in (q_refs, facet_q_refs)
            if isinstance(item, QSearchResolution) and item.degraded
        ]
        search_warning = degraded_resolutions[0].warning if degraded_resolutions else None
        include_live_attachments = include_live or live_only
        project_live_map = _live_attachment_map(session, project_id) if live_only else None
        live_refs = set(project_live_map) if project_live_map is not None else None

        # World-only asset gallery by default: resolve the project's non-world
        # (operational) entity-type names once and pass them
        # to list/count/facets so the ENTITY-kind rows they exclude stay
        # consistent. ``None`` means reveal every stratum. Empty (no non-world
        # types) also means no exclusion, so pre-stratification projects are
        # unchanged.
        # A name search should find operational objects too: when the user is
        # actively searching, reveal every stratum so e.g. a GL account surfaces.
        # The empty-query asset gallery stays world-only.
        excluded_entity_types = None
        searching = bool(q and q.strip())
        if not show_all_strata and not searching:
            from backend.modules.ontology.identity_resolution.type_scope import (
                world_view_excluded_entity_types,
            )
            from backend.modules.ontology.read_model_entities import project_tenant_id

            excluded_entity_types = sorted(
                world_view_excluded_entity_types(
                    session,
                    tenant_id=project_tenant_id(session, project_id),
                    project_id=project_id,
                )
            )

        assets = list_project_assets(
            session,
            project_id,
            kinds=kind,
            owner_id=owner_id,
            freshness=freshness,
            quality_status=quality_status,
            tags=tag,
            q=q,
            q_refs=q_refs,
            include_archived=include_archived,
            sort=sort,
            direction=direction,
            limit=limit,
            offset=offset,
            include_asset_details=include_asset_details,
            include_avatars=include_avatars,
            include_thumbnails=include_thumbnails,
            asset_refs=live_refs,
            entity_types=entity_type,
            entity_property_filters=entity_property_filters,
            excluded_entity_types=excluded_entity_types,
        )
        if any(asset.kind == AssetKind.ENTITY for asset in assets):
            entity_type_marks = {
                row.name: row
                for row in list_type_definitions(
                    session,
                    tenant_id=project.tenant_id,
                    project_id=project.id,
                )
            }
            assets = [
                asset.model_copy(update=entity_type_mark(entity_type_marks.get(asset.entity_type)))
                if asset.kind == AssetKind.ENTITY and asset.entity_type
                else asset
                for asset in assets
            ]
        visible_refs = {(asset.kind.value, asset.id) for asset in assets}
        live_map = {}
        if include_live_attachments:
            live_map = (
                project_live_map
                if project_live_map is not None
                else _live_attachment_map(session, project_id, asset_refs=visible_refs)
            )
        assets = [
            asset.model_copy(update={"live": live_map.get((asset.kind.value, asset.id))})
            for asset in assets
        ]
        if include_total:
            total = count_project_assets(
                session,
                project_id,
                kinds=kind,
                owner_id=owner_id,
                freshness=freshness,
                quality_status=quality_status,
                tags=tag,
                q=q,
                q_refs=q_refs,
                include_archived=include_archived,
                asset_refs=live_refs,
                entity_types=entity_type,
                entity_property_filters=entity_property_filters,
                excluded_entity_types=excluded_entity_types,
            )
            total_exact = True
        else:
            total = offset + len(assets) + (1 if len(assets) == limit else 0)
            total_exact = len(assets) < limit

        counts = (
            kind_facet_counts(
                session,
                project_id,
                owner_id=owner_id,
                freshness=freshness,
                quality_status=quality_status,
                tags=tag,
                q=q,
                q_refs=facet_q_refs,
                include_archived=include_archived,
                asset_refs=live_refs,
                excluded_entity_types=excluded_entity_types,
            )
            if include_facets
            else {}
        )
        tag_counts = (
            tag_facet_counts(
                session,
                project_id,
                kinds=kind,
                owner_id=owner_id,
                freshness=freshness,
                quality_status=quality_status,
                q=q,
                q_refs=q_refs,
                include_archived=include_archived,
                asset_refs=live_refs,
                limit=tag_facet_limit,
            )
            if include_tag_facets
            else {}
        )

        facets = [
            WorkspaceFacet(
                kind=info.kind,
                display_name=info.display_name,
                display_plural=info.display_plural,
                icon=info.icon,
                count=counts.get(info.kind, 0),
            )
            for info in gallery_visible_kinds()
            if include_facets and info.is_project_scoped
        ]
        tag_facets = [
            TagFacet(label=label, count=count) for label, count in sorted(tag_counts.items())
        ]

        return WorkspaceResponse(
            project_id=project_id,
            total=total,
            total_exact=total_exact,
            limit=limit,
            offset=offset,
            assets=assets,
            facets=facets,
            tag_facets=tag_facets,
            search_degraded=bool(degraded_resolutions),
            search_warning=search_warning,
        )


_LIVE_RUN_STATUSES = {
    ManagedPipelineRunStatus.PENDING.value,
    ManagedPipelineRunStatus.RUNNING.value,
}


def _asset_ref_from_output(raw: dict) -> tuple[str, uuid.UUID] | None:
    kind = raw.get("asset_kind")
    raw_id = raw.get("asset_id") or raw.get("source_asset_id")
    if not isinstance(kind, str) or not isinstance(raw_id, str):
        return None
    try:
        return kind, uuid.UUID(raw_id)
    except ValueError:
        return None


def _live_attachment_map(
    session: Session,
    project_id: uuid.UUID,
    *,
    asset_refs: set[tuple[str, uuid.UUID]] | None = None,
) -> dict[tuple[str, uuid.UUID], AssetLiveAttachment]:
    """Return live-source attachments for assets in a project.

    Stream runs are the heavyweight process. Assets produced by stream
    runs are attached directly so operators can pause or resume them.
    """

    if asset_refs is not None and not asset_refs:
        return {}

    direct_refs = asset_refs
    output_node_exists = (
        select(ManagedPipelineRunNode.id)
        .where(ManagedPipelineRunNode.run_id == ManagedPipelineRun.id)
        .where(col(ManagedPipelineRunNode.output_assets) != [])
        .limit(1)
    )
    latest_output_stream_run = (
        select(col(ManagedPipelineRun.id).label("run_id"))
        .where(ManagedPipelineRun.project_id == project_id)
        .where(ManagedPipelineRun.trigger_id == ManagedPipelineTrigger.id)
        .where(ManagedPipelineRun.trigger_reason == "stream")
        .where(
            sa.or_(
                col(ManagedPipelineRun.output_assets) != [],
                sa.exists(output_node_exists),
            )
        )
        .order_by(
            col(ManagedPipelineRun.updated_at).desc(),
            col(ManagedPipelineRun.created_at).desc(),
        )
        .limit(1)
        .lateral("latest_output_stream_run")
    )
    latest_open_stream_run = (
        select(col(ManagedPipelineRun.id).label("run_id"))
        .where(ManagedPipelineRun.project_id == project_id)
        .where(ManagedPipelineRun.trigger_id == ManagedPipelineTrigger.id)
        .where(ManagedPipelineRun.trigger_reason == "stream")
        .where(col(ManagedPipelineRun.status).in_(_LIVE_RUN_STATUSES))
        .order_by(
            col(ManagedPipelineRun.updated_at).desc(),
            col(ManagedPipelineRun.created_at).desc(),
        )
        .limit(1)
        .lateral("latest_open_stream_run")
    )
    trigger_rows = session.exec(
        select(
            latest_output_stream_run.c.run_id.label("output_run_id"),
            latest_open_stream_run.c.run_id.label("control_run_id"),
            ManagedPipelineDefinition,
            ManagedPipelineTrigger,
        )
        .join(
            ManagedPipelineDefinition,
            col(ManagedPipelineDefinition.id) == col(ManagedPipelineTrigger.definition_id),
        )
        .join(latest_output_stream_run, sa.true())
        .outerjoin(latest_open_stream_run, sa.true())
        .where(ManagedPipelineTrigger.project_id == project_id)
        .where(ManagedPipelineTrigger.trigger_type == "stream")
        .where(col(ManagedPipelineDefinition.archived_at).is_(None))
        .order_by(
            col(ManagedPipelineTrigger.updated_at).desc(),
            col(ManagedPipelineTrigger.created_at).desc(),
        )
    ).all()
    if not trigger_rows:
        return {}

    run_ids = {
        run_id
        for output_run_id, control_run_id, _definition, _trigger in trigger_rows
        for run_id in (output_run_id, control_run_id)
        if run_id is not None
    }
    runs_by_id = {
        run.id: run
        for run in session.exec(
            select(ManagedPipelineRun).where(col(ManagedPipelineRun.id).in_(run_ids))
        ).all()
    }
    nodes_by_run: dict[uuid.UUID, list[ManagedPipelineRunNode]] = {run_id: [] for run_id in run_ids}
    node_rows = session.exec(
        select(ManagedPipelineRunNode).where(col(ManagedPipelineRunNode.run_id).in_(run_ids))
    ).all()
    for node in node_rows:
        nodes_by_run.setdefault(node.run_id, []).append(node)

    latest_by_ref: dict[tuple[str, uuid.UUID], AssetLiveAttachment] = {}
    for output_run_id, control_run_id, definition, trigger in trigger_rows:
        output_run = runs_by_id.get(output_run_id)
        if output_run is None:
            continue
        control_run = runs_by_id.get(control_run_id) or output_run
        refs: set[tuple[str, uuid.UUID]] = set()
        for raw in output_run.output_assets or []:
            ref = _asset_ref_from_output(raw)
            if ref is not None:
                refs.add(ref)
        for node in nodes_by_run.get(output_run.id, []):
            for raw in node.output_assets or []:
                ref = _asset_ref_from_output(raw)
                if ref is not None:
                    refs.add(ref)
        if not refs:
            continue
        state = "running" if control_run.status in _LIVE_RUN_STATUSES else "paused"
        for kind, asset_id in refs:
            if direct_refs is not None and (kind, asset_id) not in direct_refs:
                continue
            attachment = AssetLiveAttachment(
                state=state,
                run_id=control_run.id,
                definition_id=definition.id,
                trigger_id=trigger.id,
                trigger_key=trigger.trigger_key,
                pipeline_name=definition.name,
                run_status=control_run.status,
                attached_via="stream_output",
                updated_at=control_run.updated_at,
            )
            latest_by_ref.setdefault((kind, asset_id), attachment)
    return latest_by_ref
