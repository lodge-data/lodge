"""Unified asset descriptor returned by the workspace union service.

Every asset kind — entity, datatable, document, network mapping,
network workspace, publication —
materializes into an :class:`AssetDescriptor` for the project
workspace view. Downstream features (filter bar, lineage sidepanel,
search results, admin catalog) consume this shape so they don't need
to know which underlying table a row came from.
"""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from pydantic import BaseModel

from backend.modules.assets.types import AssetKind


class AssetTagView(BaseModel):
    """Thin per-tag entry embedded on :class:`AssetDescriptor`."""

    label: str
    color: Optional[str] = None


class AssetRefLabel(BaseModel):
    """A named reference to another asset in the same project."""

    kind: AssetKind
    id: uuid.UUID
    name: str


class AssetThumbnailHint(BaseModel):
    """Cheap, batch-loaded extras the frontend uses to render a real,
    content-aware thumbnail (not a generic kind icon).

    All fields are optional — kinds that have no meaningful enrichment
    omit them. Loaded by a single batched query per workspace kind in
    :func:`backend.modules.assets.workspace_service.list_project_assets`,
    so populating these does NOT add a per-row roundtrip.
    """

    #: Source-type discriminator for a network workspace
    #: (``"entities"`` or ``"mapping"``); the thumbnail uses it to
    #: pick a layout that matches the workspace's actual shape.
    source_type: Optional[str] = None
    #: Real text extracted from the asset itself, e.g. the first
    #: chunk for a text-like document. Deliberately not populated
    #: from document workspace index text because that is not a
    #: rendered DOCX preview.
    preview_text: Optional[str] = None
    #: MIME/content format for document-like assets. The frontend uses
    #: this to avoid pretending an extracted-text cache is a rendered
    #: preview of a binary document.
    mime_type: Optional[str] = None
    content_format: Optional[str] = None
    #: Current extraction/indexing state for document assets. This keeps
    #: zero chunks from being presented as a finished result while a worker
    #: is still materializing the document.
    processing_status: Optional[str] = None
    #: Real column names for tabular assets.
    columns: list[str] = []
    #: Real authored source for code-backed assets.
    source_code: Optional[str] = None


class AssetLiveAttachment(BaseModel):
    """Live stream process attached to this asset.

    The workspace view uses this to surface heavyweight live producers
    directly on asset rows. ``state`` is intentionally coarse:
    ``running`` means pausing cancels the active stream run; ``paused``
    means resuming starts the same stream trigger again.
    """

    state: str
    run_id: uuid.UUID
    definition_id: uuid.UUID
    trigger_id: Optional[uuid.UUID] = None
    trigger_key: Optional[str] = None
    pipeline_name: str
    run_status: str
    attached_via: str
    updated_at: datetime


class AssetDescriptor(BaseModel):
    """Normalized view of an asset across every registered kind.

    ``size_metric``, ``owner_id``, and ``source_ref`` are optional
    because some asset kinds don't carry a meaningful value for them
    (for example, entities have no owner beyond project ownership).
    """

    id: uuid.UUID
    kind: AssetKind
    name: str
    project_id: Optional[uuid.UUID]
    tenant_id: Optional[uuid.UUID]
    created_at: datetime
    updated_at: datetime
    archived_at: Optional[datetime] = None
    #: Timestamp of the most recent ``asset_materializations`` event for
    #: this asset. ``None`` until a pipeline run (or the backfill)
    #: emits one; distinct from ``updated_at`` which bumps on any row
    #: mutation (rename, tag, archive) — materialization tracks when
    #: the asset's *contents* were last written.
    last_materialized_at: Optional[datetime] = None
    #: Lineage-based staleness status, computed in batch by
    #: :func:`backend.modules.lineage.staleness.compute_staleness_verdicts`:
    #: ``stale`` when a direct upstream materialized after this asset (its
    #: own step must run); ``upstream_pending`` when not stale but a step
    #: further up is, so a change is on its way; ``fresh`` otherwise;
    #: ``unknown`` when this asset has no materialization event yet
    #: (absence of data, not implicitly fresh).
    staleness: Optional[str] = None
    #: For ``upstream_pending``: the nearest upstream step that must run
    #: first, when it belongs to the same project. ``None`` otherwise.
    staleness_pending_on: Optional[AssetRefLabel] = None
    #: Derived data-quality status across enabled rules for this asset:
    #: pass/fail/error/not_run/no_rules.
    quality_status: str = "no_rules"
    #: Concrete ontology type for entity assets. ``None`` for all other
    #: asset kinds so callers can render one compact descriptor shape.
    entity_type: Optional[str] = None
    #: Configured presentation icon for the concrete entity type. Kept
    #: separate from ``entity_type`` so clients never infer visuals from names.
    entity_type_icon: Optional[str] = None
    #: Configured ``#rrggbb`` color for the concrete entity type, paired with
    #: ``entity_type_icon`` wherever the type mark stands in for a picture.
    entity_type_color: Optional[str] = None
    size_metric: Optional[int] = None
    #: Number of source entity records represented by this canonical entity.
    #: ``None`` for non-entity assets; one for an unmerged entity.
    merged_record_count: Optional[int] = None
    owner_id: Optional[uuid.UUID] = None
    source_ref: Optional[uuid.UUID] = None
    tags: list[AssetTagView] = []
    #: Optional kind-specific data the frontend uses to draw a
    #: content-aware thumbnail. ``None`` for kinds that don't need
    #: enrichment beyond what's already on this descriptor.
    thumbnail: Optional[AssetThumbnailHint] = None
    #: URL of the captured screenshot of this workspace's standalone
    #: page, when the snapshotter has one. A real render, never a
    #: drawn facsimile; ``None`` is the honest "no snapshot yet".
    screenshot_url: Optional[str] = None
    screenshot_captured_at: Optional[datetime] = None
    #: Serve URL for this asset's own picture, or ``None`` when it has none
    #: and the kind mark stands in. Batched into the listing query rather than
    #: fetched per row: a page of a few hundred assets would otherwise issue a
    #: request each, which is what decides whether the list feels instant.
    avatar_url: Optional[str] = None
    #: Optional live stream process currently or recently attached to
    #: this asset. ``None`` means the asset is not connected to a live
    #: source.
    live: Optional[AssetLiveAttachment] = None
