"""Lineage query API route declarations."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from fastapi.responses import Response

from backend.api.asset_lineage.citations import (
    record_citation_correction,
    run_asset_citations_query,
)
from backend.api.asset_lineage.schemas import (
    AssetTraceResponse,
    CitationCorrectionCreate,
    CitationCorrectionOut,
    CitationsResponse,
    LineageResponse,
    ProvenanceScanResponse,
)
from backend.api.asset_lineage.trace import (
    parse_trace_locator,
    run_trace_query,
    run_upstream_evidence_summary,
)
from backend.api.asset_lineage_graph.bundle import build_lineage_bundle_response
from backend.api.asset_lineage_graph.query import run_asset_lineage_query
from backend.api.auth import get_current_user
from backend.api.ontology.read_budget import gateway_read_budget
from backend.core.auth.base import AuthUser
from backend.modules.assets import AssetKind
from backend.modules.lineage import LineageDirection, TraceLocatorRole
from backend.modules.lineage.bundle import DEFAULT_DEPTH as BUNDLE_DEFAULT_DEPTH
from backend.modules.lineage.bundle import DEFAULT_MAX_BYTES as BUNDLE_DEFAULT_MAX_BYTES

router = APIRouter(prefix="/assets", tags=["lineage"])
corrections_router = APIRouter(prefix="/citations", tags=["lineage"])

_BUNDLE_MAX_DEPTH = 10
_BUNDLE_MIN_BYTES = 1024
_BUNDLE_MAX_BYTES_CAP = 2 * 1024 * 1024 * 1024


@router.get(
    "/{kind}/{asset_id}/lineage",
    response_model=LineageResponse,
    status_code=status.HTTP_200_OK,
)
# The full walk has no cap of its own, so its database work stops with the
# gateway's deadline and answers a retryable 503, never a truncated chain.
@gateway_read_budget
def get_asset_lineage(
    kind: AssetKind,
    asset_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    direction: LineageDirection = Query(default=LineageDirection.BOTH),
    depth: int = Query(default=2, ge=0, le=10),
    max_nodes: int = Query(default=250, ge=1, le=2000),
    max_edges: int = Query(default=750, ge=0, le=5000),
    max_ms: int = Query(default=1000, ge=1, le=5000),
    full: bool = Query(
        default=False,
        description=(
            "Walk every upstream hop to the original sources, with no depth, node, "
            "edge or time limit. Requires direction=upstream."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> LineageResponse:
    """Return the asset-level lineage graph around an origin asset.

    ``max_nodes`` and ``max_edges`` are bounded by default: a freshly
    materialized table can put tens of thousands of assets within a few
    hops, and an uncapped walk stays inside the time budget while
    returning a payload no browser can render. Truncation is reported
    via ``limits.node_limit_reached`` / ``limits.edge_limit_reached``.

    ``full=true`` is the provenance read: the upstream closure is finite and
    is always returned whole, so a source chain never stops at a middle step.
    """

    if full and direction is not LineageDirection.UPSTREAM:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="full=true walks upstream only; pass direction=upstream.",
        )
    return run_asset_lineage_query(
        kind=kind,
        asset_id=asset_id,
        direction=direction,
        depth=depth,
        max_nodes=max_nodes,
        max_edges=max_edges,
        max_ms=max_ms,
        user=user,
        project_id=project_id,
        full=full,
    )


@router.get(
    "/{kind}/{asset_id}/upstream-evidence",
    response_model=AssetTraceResponse,
    status_code=status.HTTP_200_OK,
)
def get_asset_upstream_evidence(
    kind: AssetKind,
    asset_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    user: AuthUser = Depends(get_current_user),
) -> AssetTraceResponse:
    """Return grouped upstream evidence feeding an asset."""

    return run_upstream_evidence_summary(
        kind=kind, asset_id=asset_id, user=user, project_id=project_id
    )


@router.get(
    "/{kind}/{asset_id}/trace",
    response_model=AssetTraceResponse,
    status_code=status.HTTP_200_OK,
)
def get_asset_trace(
    kind: AssetKind,
    asset_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    direction: LineageDirection = Query(default=LineageDirection.BOTH),
    depth: int = Query(default=3, ge=0, le=10),
    max_nodes: int = Query(default=100, ge=1, le=500),
    max_ms: int = Query(default=1000, ge=1, le=5000),
    locator: str | None = Query(
        default=None,
        description="Optional JSON locator that filters the origin's first hop.",
    ),
    locator_role: TraceLocatorRole = Query(default=TraceLocatorRole.AUTO),
    user: AuthUser = Depends(get_current_user),
) -> AssetTraceResponse:
    """Trace asset lineage in the requested direction with optional locator focus."""

    return run_trace_query(
        kind=kind,
        asset_id=asset_id,
        direction=direction,
        depth=depth,
        max_nodes=max_nodes,
        max_ms=max_ms,
        locator_payload=parse_trace_locator(kind, locator=locator),
        locator_role=locator_role,
        user=user,
        project_id=project_id,
    )


@router.get(
    "/{kind}/{asset_id}/provenance-scan",
    response_model=ProvenanceScanResponse,
    status_code=status.HTTP_200_OK,
)
def get_asset_provenance_scan(
    kind: AssetKind,
    asset_id: uuid.UUID,
    depth: int = Query(default=6, ge=0, le=10),
    max_nodes: int = Query(default=500, ge=1, le=1000),
    max_ms: int = Query(default=2000, ge=1, le=5000),
    user: AuthUser = Depends(get_current_user),
) -> ProvenanceScanResponse:
    """Return an evidence-based AI/downstream provenance scan for an asset."""

    from backend.api.assets.provenance_scan import run_provenance_scan

    return run_provenance_scan(
        kind=kind,
        asset_id=asset_id,
        user=user,
        depth=depth,
        max_nodes=max_nodes,
        max_ms=max_ms,
    )


@router.get(
    "/{kind}/{asset_id}/impact",
    response_model=AssetTraceResponse,
    status_code=status.HTTP_200_OK,
)
def get_asset_impact(
    kind: AssetKind,
    asset_id: uuid.UUID,
    depth: int = Query(default=3, ge=0, le=10),
    max_nodes: int = Query(default=100, ge=1, le=500),
    max_ms: int = Query(default=1000, ge=1, le=5000),
    locator: str | None = Query(
        default=None,
        description="Optional JSON source locator for value-level downstream impact.",
    ),
    locator_role: TraceLocatorRole = Query(default=TraceLocatorRole.AUTO),
    user: AuthUser = Depends(get_current_user),
) -> AssetTraceResponse:
    """Trace value-level downstream impact from an asset."""

    return run_trace_query(
        kind=kind,
        asset_id=asset_id,
        direction=LineageDirection.DOWNSTREAM,
        depth=depth,
        max_nodes=max_nodes,
        max_ms=max_ms,
        locator_payload=parse_trace_locator(kind, locator=locator),
        locator_role=locator_role,
        user=user,
    )


@router.get(
    "/{kind}/{asset_id}/explain",
    response_model=AssetTraceResponse,
    status_code=status.HTTP_200_OK,
)
def explain_asset_value(
    kind: AssetKind,
    asset_id: uuid.UUID,
    depth: int = Query(default=3, ge=0, le=10),
    max_nodes: int = Query(default=100, ge=1, le=500),
    max_ms: int = Query(default=1000, ge=1, le=5000),
    locator: str | None = Query(
        default=None,
        description="Optional JSON target locator for value-level upstream explanation.",
    ),
    property_name: str | None = Query(
        default=None,
        max_length=128,
        description='Shortcut for entity property traces; expands to {"property": name}.',
    ),
    locator_role: TraceLocatorRole = Query(default=TraceLocatorRole.AUTO),
    user: AuthUser = Depends(get_current_user),
) -> AssetTraceResponse:
    """Trace value-level upstream evidence for an asset."""

    return run_trace_query(
        kind=kind,
        asset_id=asset_id,
        direction=LineageDirection.UPSTREAM,
        depth=depth,
        max_nodes=max_nodes,
        max_ms=max_ms,
        locator_payload=parse_trace_locator(
            kind,
            locator=locator,
            property_name=property_name,
        ),
        locator_role=locator_role,
        user=user,
    )


@router.get(
    "/{kind}/{asset_id}/citations",
    response_model=CitationsResponse,
    status_code=status.HTTP_200_OK,
)
def get_asset_citations(
    kind: AssetKind,
    asset_id: uuid.UUID,
    project_id: uuid.UUID | None = Query(default=None),
    direction: str | None = Query(
        default=None,
        description=(
            "Filter by edge direction. ``incoming`` returns only "
            "citations where another asset cites this one; "
            "``outgoing`` returns only citations where this asset "
            "cites another. Omit to get both (default)."
        ),
        pattern="^(incoming|outgoing)$",
    ),
    emitter_kind: str | None = Query(
        default=None,
        description=(
            "Filter by ``emitter_kind`` column — typically "
            "``user_direct`` to scope the outgoing-citations panel "
            "to user-authored citations only, or ``agent`` to "
            "show only agent-emitted ones. Omit for all kinds."
        ),
        max_length=32,
    ),
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0),
    user: AuthUser = Depends(get_current_user),
) -> CitationsResponse:
    """List citation edges touching an asset."""

    return run_asset_citations_query(
        kind=kind,
        asset_id=asset_id,
        direction=direction,
        emitter_kind=emitter_kind,
        limit=limit,
        offset=offset,
        user=user,
        project_id=project_id,
    )


@corrections_router.post(
    "/{edge_id}/corrections",
    response_model=CitationCorrectionOut,
    status_code=status.HTTP_201_CREATED,
)
def post_citation_correction(
    edge_id: uuid.UUID,
    payload: CitationCorrectionCreate,
    user: AuthUser = Depends(get_current_user),
) -> CitationCorrectionOut:
    """Flag a citation edge as wrong for admin review."""

    return record_citation_correction(edge_id=edge_id, payload=payload, user=user)


@router.get(
    "/{kind}/{asset_id}/lineage-bundle.zip",
    response_class=Response,
    status_code=status.HTTP_200_OK,
)
def get_asset_lineage_bundle(
    kind: AssetKind,
    asset_id: uuid.UUID,
    depth: int = Query(
        default=BUNDLE_DEFAULT_DEPTH,
        ge=0,
        le=_BUNDLE_MAX_DEPTH,
        description=(
            "BFS depth in edges from the origin asset. ``0`` returns "
            "just the origin's content + a manifest with no edges. "
            "Default 10 matches the lineage endpoint's cap."
        ),
    ),
    max_bytes: int = Query(
        default=BUNDLE_DEFAULT_MAX_BYTES,
        ge=_BUNDLE_MIN_BYTES,
        le=_BUNDLE_MAX_BYTES_CAP,
        description=(
            "Total bundle size cap in bytes. Default 500 MiB; assets "
            "that would push the bundle past the cap are recorded in "
            "the manifest with their content omitted."
        ),
    ),
    user: AuthUser = Depends(get_current_user),
) -> Response:
    """Materialize an asset lineage subgraph as a downloadable ZIP."""

    return build_lineage_bundle_response(
        kind=kind,
        asset_id=asset_id,
        depth=depth,
        max_bytes=max_bytes,
        user=user,
    )
