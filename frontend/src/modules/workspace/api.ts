import { apiFetch } from "@/api/client";

export type AssetKind =
  | "entity"
  | "ontology_operation"
  | "tabular_ontology_mapping"
  | "connector"
  | "datatable"
  | "document"
  | "file"
  | "video"
  | "video_workspace"
  | "document_workspace"
  | "network_mapping"
  | "network_workspace"
  | "published_dataset"
  | "transform"
  | "workflow_automation"
  | "spreadsheet_workspace"
  | "ontology_workspace"
  | "ontology_studio"
  | "app_workspace"
  | "model";

export interface AssetTagView {
  label: string;
  color: string | null;
}

/** Lineage staleness signal. Named type so callers that branch on the
 * value (filter predicates, badge renderers) don't drift from the
 * server's enum. Distinct from ``Freshness`` below, which buckets raw
 * age rather than lineage-derived staleness. */
export type AssetStaleness = "fresh" | "stale" | "upstream_pending" | "unknown";

/** Another asset in the same project, named for display. */
export interface AssetRefLabel {
  kind: AssetKind;
  id: string;
  name: string;
}
export type AssetQualityStatus =
  "pass" | "fail" | "error" | "not_run" | "no_rules";

/** Cheap kind-specific extras the server batches in for thumbnail
 * rendering. ``null`` for kinds that don't need any enrichment beyond
 * the descriptor's existing fields. */
export interface AssetThumbnailHint {
  /** Network workspace source: ``"entities"`` or ``"mapping"``. */
  source_type: string | null;
  /** Real text extracted from the asset itself. */
  preview_text?: string | null;
  /** MIME/content format for document-like assets. */
  mime_type?: string | null;
  content_format?: string | null;
  /** Current extraction/indexing state for document assets. */
  processing_status?: string | null;
  /** Real column names for tabular assets. */
  columns?: string[];
  /** Real authored source for code-backed assets. */
  source_code?: string | null;
}

export interface AssetDescriptor {
  id: string;
  kind: AssetKind;
  name: string;
  project_id: string | null;
  tenant_id: string | null;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
  /** Timestamp of the most recent ``asset_materializations`` event for
   * this asset. ``null`` until a pipeline run (or backfill) emits one;
   * distinct from ``updated_at`` which bumps on any row mutation. */
  last_materialized_at: string | null;
  /** Lineage-based staleness: ``stale`` when a direct upstream
   * materialized more recently (this asset's own step must run);
   * ``upstream_pending`` when a step further up must run first;
   * ``fresh`` otherwise; ``unknown`` when this asset has no
   * materialization event yet. ``null`` when details were not loaded. */
  staleness: AssetStaleness | null;
  /** For ``upstream_pending``: the nearest step that must run first,
   * when it is visible in this project. */
  staleness_pending_on?: AssetRefLabel | null;
  quality_status: AssetQualityStatus;
  entity_type: string | null;
  entity_type_icon?: string | null;
  entity_type_color?: string | null;
  size_metric: number | null;
  merged_record_count?: number | null;
  owner_id: string | null;
  source_ref: string | null;
  tags: AssetTagView[];
  thumbnail: AssetThumbnailHint | null;
  /** Serve URL for this asset's own picture, or null when it has none and the
   * kind mark stands in. Batched into the listing query, not fetched per row. */
  avatar_url: string | null;
  /** Captured screenshot of the workspace's standalone page; null
   * until the snapshotter has visited it. */
  screenshot_url?: string | null;
  screenshot_captured_at?: string | null;
  live: AssetLiveAttachment | null;
}

export interface AssetLiveAttachment {
  state: "running" | "paused" | "pausing" | "resuming";
  run_id: string;
  definition_id: string;
  trigger_id: string | null;
  trigger_key: string | null;
  pipeline_name: string;
  run_status: string;
  attached_via: string;
  updated_at: string;
}

export interface WorkspaceFacet {
  kind: AssetKind;
  display_name: string;
  display_plural: string;
  icon: string;
  count: number;
}

export interface TagFacet {
  label: string;
  count: number;
}

export interface WorkspaceResponse {
  project_id: string;
  total: number;
  total_exact: boolean;
  limit: number;
  offset: number;
  assets: AssetDescriptor[];
  facets: WorkspaceFacet[];
  tag_facets: TagFacet[];
  search_degraded: boolean;
  search_warning: string | null;
}

export type Freshness = "fresh" | "recent" | "stale";

export type SortField =
  "updated_at" | "created_at" | "name" | "kind" | "size_metric";

export type SortDirection = "asc" | "desc";

export interface WorkspaceQuery {
  kind?: AssetKind[];
  owner_id?: string | null;
  freshness?: Freshness | null;
  quality_status?: AssetQualityStatus[] | null;
  tag?: string[];
  /** Entity-type names; applying any narrows results to entity assets. */
  entity_type?: string[];
  /** Serialized ``key:op:value`` property filters (see
   * ``@/lib/propertyFilterParams``); also narrows to entity assets. */
  prop?: string[];
  q?: string | null;
  include_archived?: boolean;
  /** Include operational-stratum entities in the listing (mixed-strata
   * projects hide them from the default world view). */
  show_all_strata?: boolean;
  sort?: SortField;
  direction?: SortDirection;
  limit?: number;
  offset?: number;
  include_total?: boolean;
  include_facets?: boolean;
  include_tag_facets?: boolean;
  include_asset_details?: boolean;
  include_avatars?: boolean;
  include_thumbnails?: boolean;
  include_live?: boolean;
  live_only?: boolean;
  signal?: AbortSignal;
}

export async function fetchProjectWorkspace(
  projectId: string,
  query: WorkspaceQuery = {},
): Promise<WorkspaceResponse> {
  const params = new URLSearchParams();
  if (query.kind) {
    for (const k of query.kind) params.append("kind", k);
  }
  if (query.tag) {
    for (const t of query.tag) params.append("tag", t);
  }
  if (query.entity_type) {
    for (const t of query.entity_type) params.append("entity_type", t);
  }
  if (query.prop) {
    for (const p of query.prop) params.append("prop", p);
  }
  if (query.owner_id) params.set("owner_id", query.owner_id);
  if (query.freshness) params.set("freshness", query.freshness);
  for (const status of query.quality_status ?? []) {
    params.append("quality_status", status);
  }
  if (query.q) params.set("q", query.q);
  if (query.include_archived) params.set("include_archived", "true");
  if (query.show_all_strata) params.set("show_all_strata", "true");
  if (query.sort) params.set("sort", query.sort);
  if (query.direction) params.set("direction", query.direction);
  if (query.limit !== undefined) params.set("limit", String(query.limit));
  if (query.offset !== undefined) params.set("offset", String(query.offset));
  if (query.include_total !== undefined) {
    params.set("include_total", String(query.include_total));
  }
  if (query.include_facets !== undefined) {
    params.set("include_facets", String(query.include_facets));
  }
  if (query.include_tag_facets !== undefined) {
    params.set("include_tag_facets", String(query.include_tag_facets));
  }
  if (query.include_asset_details !== undefined) {
    params.set("include_asset_details", String(query.include_asset_details));
  }
  if (query.include_avatars !== undefined) params.set("include_avatars", String(query.include_avatars));
  if (query.include_thumbnails !== undefined) {
    params.set("include_thumbnails", String(query.include_thumbnails));
  }
  if (query.include_live !== undefined) {
    params.set("include_live", String(query.include_live));
  }
  if (query.live_only !== undefined) {
    params.set("live_only", String(query.live_only));
  }

  const qs = params.toString();
  const path = `/projects/${projectId}/workspace${qs ? `?${qs}` : ""}`;
  return apiFetch<WorkspaceResponse>(path, { signal: query.signal });
}

export interface AssetTagRead {
  id: string;
  project_id: string;
  asset_kind: AssetKind;
  asset_id: string;
  label: string;
  color: string | null;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreateTagBody {
  asset_kind: AssetKind;
  asset_id: string;
  label: string;
  color?: string | null;
}

export async function createAssetTag(
  projectId: string,
  body: CreateTagBody,
): Promise<AssetTagRead> {
  return apiFetch<AssetTagRead>(`/projects/${projectId}/tags`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function deleteAssetTagByLabel(
  projectId: string,
  kind: AssetKind,
  assetId: string,
  label: string,
): Promise<void> {
  const qs = new URLSearchParams({
    asset_kind: kind,
    asset_id: assetId,
    label,
  }).toString();
  await apiFetch<void>(`/projects/${projectId}/tags?${qs}`, {
    method: "DELETE",
  });
}

export async function fetchProjectTagLabels(projectId: string): Promise<AssetTagView[]> {
  const path = `/projects/${projectId}/tags/labels?include_colors=true`;
  const labels = await apiFetch<(string | AssetTagView)[]>(path);
  return labels.map((tag) => typeof tag === "string" ? { label: tag, color: null } : tag);
}

export async function archiveAsset(
  kind: AssetKind,
  assetId: string,
): Promise<void> {
  await apiFetch<void>(`/assets/${kind}/${assetId}/archive`, {
    method: "POST",
  });
}

export async function restoreAsset(
  kind: AssetKind,
  assetId: string,
): Promise<void> {
  await apiFetch<void>(`/assets/${kind}/${assetId}/restore`, {
    method: "POST",
  });
}

export type DependencyImpactAction = "archive" | "delete" | "restore";

export interface DependencyImpactNode {
  kind: AssetKind;
  id: string;
  depth: number;
  name: string | null;
  project_id: string | null;
  archived_at: string | null;
  accessible: boolean;
  missing: boolean;
}

export interface DependencyImpactSummary {
  direct_count: number;
  total_count: number;
  inaccessible_count: number;
  missing_count: number;
}

export interface DependencyImpactPreview {
  action: DependencyImpactAction;
  origin: DependencyImpactNode;
  upstream: DependencyImpactNode[];
  downstream: DependencyImpactNode[];
  upstream_summary: DependencyImpactSummary;
  downstream_summary: DependencyImpactSummary;
}

export async function fetchAssetDependencyImpact(
  kind: AssetKind,
  assetId: string,
  action: DependencyImpactAction,
  signal?: AbortSignal,
): Promise<DependencyImpactPreview> {
  const params = new URLSearchParams({ action });
  return apiFetch<DependencyImpactPreview>(
    `/assets/${kind}/${assetId}/dependency-impact?${params.toString()}`,
    { signal },
  );
}

// ---------------------------------------------------------------------------
// Asset collections (server-backed shareable saved views)
// ---------------------------------------------------------------------------

export type CollectionVisibility = "private" | "project";

export interface AssetCollection {
  id: string;
  project_id: string;
  name: string;
  description: string | null;
  color: string | null;
  /** Filter / sort / groupBy snapshot the gallery hydrates from when
   * the collection is applied. Shape is intentionally free-form
   * (JSONB on the backend) — see :type:`SavedView` in
   * ``./savedViews.ts`` for the canonical client-side payload. */
  filter_state: Record<string, unknown>;
  visibility: CollectionVisibility;
  created_by: string;
  created_at: string;
  updated_at: string;
  archived_at: string | null;
}

export interface CreateCollectionBody {
  name: string;
  description?: string | null;
  color?: string | null;
  filter_state?: Record<string, unknown>;
  visibility?: CollectionVisibility;
}

export interface UpdateCollectionBody {
  name?: string;
  description?: string | null;
  color?: string | null;
  filter_state?: Record<string, unknown>;
  visibility?: CollectionVisibility;
}

export async function listCollections(
  projectId: string,
  options: { includeArchived?: boolean } = {},
): Promise<AssetCollection[]> {
  const params = new URLSearchParams();
  if (options.includeArchived) params.set("include_archived", "true");
  const qs = params.toString();
  return apiFetch<AssetCollection[]>(
    `/projects/${projectId}/collections${qs ? `?${qs}` : ""}`,
  );
}

export async function createCollection(
  projectId: string,
  body: CreateCollectionBody,
): Promise<AssetCollection> {
  return apiFetch<AssetCollection>(`/projects/${projectId}/collections`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function updateCollection(
  projectId: string,
  collectionId: string,
  body: UpdateCollectionBody,
): Promise<AssetCollection> {
  return apiFetch<AssetCollection>(
    `/projects/${projectId}/collections/${collectionId}`,
    {
      method: "PATCH",
      body: JSON.stringify(body),
    },
  );
}

export async function archiveCollection(
  projectId: string,
  collectionId: string,
): Promise<void> {
  await apiFetch<void>(`/projects/${projectId}/collections/${collectionId}`, {
    method: "DELETE",
  });
}

// ---------------------------------------------------------------------------
// Project-level asset pins
// ---------------------------------------------------------------------------

export interface ProjectAssetPin {
  id: string;
  project_id: string;
  asset_kind: AssetKind;
  asset_id: string;
  sort_order: number;
  created_by: string | null;
  created_at: string;
  updated_at: string;
}

export interface CreatePinBody {
  asset_kind: AssetKind;
  asset_id: string;
  sort_order?: number;
}

export async function listPins(projectId: string): Promise<ProjectAssetPin[]> {
  return apiFetch<ProjectAssetPin[]>(`/projects/${projectId}/pins`);
}

export async function listPinDescriptors(
  projectId: string,
): Promise<AssetDescriptor[]> {
  return apiFetch<AssetDescriptor[]>(`/projects/${projectId}/pins/descriptors`);
}

export async function createPin(
  projectId: string,
  body: CreatePinBody,
): Promise<ProjectAssetPin> {
  return apiFetch<ProjectAssetPin>(`/projects/${projectId}/pins`, {
    method: "POST",
    body: JSON.stringify(body),
  });
}

export async function updatePinSortOrder(
  projectId: string,
  assetKind: AssetKind,
  assetId: string,
  sortOrder: number,
): Promise<ProjectAssetPin> {
  return apiFetch<ProjectAssetPin>(
    `/projects/${projectId}/pins/${assetKind}/${assetId}`,
    {
      method: "PATCH",
      body: JSON.stringify({ sort_order: sortOrder }),
    },
  );
}

export async function deletePin(
  projectId: string,
  assetKind: AssetKind,
  assetId: string,
): Promise<void> {
  await apiFetch<void>(`/projects/${projectId}/pins/${assetKind}/${assetId}`, {
    method: "DELETE",
  });
}
