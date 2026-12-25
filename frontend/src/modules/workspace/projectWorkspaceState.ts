import {
  parsePropertyFilterParams,
  serializePropertyFilterParams,
} from "@/lib/propertyFilterParams";
import type { WorkspaceViewMode } from "@/modules/workspace/ViewModeToggle";
import type {
  AssetDescriptor,
  AssetKind,
  Freshness,
  SortDirection,
  SortField,
  WorkspaceFacet,
  WorkspaceResponse,
} from "@/modules/workspace/api";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { WorkspaceFilters } from "@/modules/workspace/FilterBar";
import { ASSET_KINDS_ALLOWLIST } from "@/modules/workspace/projectWorkspaceFilters";
import { GROUP_BY_VALUES, type GroupBy } from "@/modules/workspace/savedViews";
import { sourceText } from "@/lib/i18n";

export const NON_TEXT_INPUT_TYPES = new Set([
  "checkbox",
  "radio",
  "button",
  "submit",
  "reset",
]);

export const PAGE_SIZE = 50;

export const STATIC_WORKSPACE_FACETS: WorkspaceFacet[] =
  ASSET_KINDS_ALLOWLIST.map((kind) => {
    const meta = getAssetKindMeta(kind);
    return {
      kind,
      display_name: sourceText(meta.displayName),
      display_plural: sourceText(meta.displayName),
      icon: "",
      count: 0,
    };
  });

export const VIEW_MODE_STORAGE_KEY = "lodge.workspace.viewMode";

export type LoadState =
  | { status: "loading" }
  | {
      status: "ready";
      data: WorkspaceResponse;
      assets: AssetDescriptor[];
      refreshing?: boolean;
    }
  | { status: "error"; message: string };

export const FRESHNESS_VALUES: readonly Freshness[] = [
  "fresh",
  "recent",
  "stale",
];

export const QUALITY_STATUS_VALUES = [
  "pass",
  "fail",
  "error",
  "not_run",
  "no_rules",
] as const;

export const SORT_FIELDS: readonly SortField[] = [
  "updated_at",
  "created_at",
  "name",
  "kind",
  "size_metric",
];

export const SORT_DIRECTIONS: readonly SortDirection[] = ["asc", "desc"];

export function readFiltersFromSearch(
  search: URLSearchParams,
): WorkspaceFilters {
  const kinds = search
    .getAll("kind")
    .filter((k): k is AssetKind =>
      (ASSET_KINDS_ALLOWLIST as readonly string[]).includes(k),
    );
  const rawFreshness = search.get("freshness");
  const freshness =
    rawFreshness &&
    (FRESHNESS_VALUES as readonly string[]).includes(rawFreshness)
      ? (rawFreshness as Freshness)
      : null;
  return {
    kinds,
    freshness,
    qualityStatuses: search
      .getAll("quality_status")
      .filter((status): status is (typeof QUALITY_STATUS_VALUES)[number] =>
        (QUALITY_STATUS_VALUES as readonly string[]).includes(status),
      ),
    ownerId: search.get("owner_id"),
    tags: search.getAll("tag"),
    includeArchived: search.get("include_archived") === "true",
    liveOnly: search.get("live") === "true",
    allStrata: search.get("all_strata") === "true",
    entityTypes: search.getAll("entity_type").filter((type) => type.length > 0),
    propertyFilters: parsePropertyFilterParams(search.getAll("prop")),
  };
}

export function writeFiltersToSearch(
  filters: WorkspaceFilters,
  existing: URLSearchParams,
): URLSearchParams {
  const next = new URLSearchParams(existing);
  next.delete("kind");
  next.delete("freshness");
  next.delete("quality_status");
  next.delete("owner_id");
  next.delete("tag");
  next.delete("include_archived");
  next.delete("live");
  next.delete("all_strata");
  next.delete("entity_type");
  next.delete("prop");
  for (const k of filters.kinds) next.append("kind", k);
  if (filters.freshness) next.set("freshness", filters.freshness);
  for (const status of filters.qualityStatuses) {
    next.append("quality_status", status);
  }
  if (filters.ownerId) next.set("owner_id", filters.ownerId);
  for (const t of filters.tags) next.append("tag", t);
  if (filters.includeArchived) next.set("include_archived", "true");
  if (filters.liveOnly) next.set("live", "true");
  if (filters.allStrata) next.set("all_strata", "true");
  for (const type of filters.entityTypes) next.append("entity_type", type);
  for (const prop of serializePropertyFilterParams(filters.propertyFilters)) {
    next.append("prop", prop);
  }
  return next;
}

export function readSortFromSearch(search: URLSearchParams): SortField {
  const rawSort = search.get("sort") ?? "updated_at";
  return (SORT_FIELDS as readonly string[]).includes(rawSort)
    ? (rawSort as SortField)
    : "updated_at";
}

export function readDirectionFromSearch(
  search: URLSearchParams,
): SortDirection {
  const rawDirection = search.get("direction") ?? "desc";
  return (SORT_DIRECTIONS as readonly string[]).includes(rawDirection)
    ? (rawDirection as SortDirection)
    : "desc";
}

export function readGroupByFromSearch(search: URLSearchParams): GroupBy {
  const rawGroupBy = search.get("groupBy") ?? "none";
  return (GROUP_BY_VALUES as readonly string[]).includes(rawGroupBy)
    ? (rawGroupBy as GroupBy)
    : "none";
}

export function readViewMode(): WorkspaceViewMode {
  try {
    const raw = window.localStorage.getItem(VIEW_MODE_STORAGE_KEY);
    return raw === "grid" ? "grid" : "list";
  } catch {
    return "list";
  }
}
