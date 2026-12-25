import type { LocalizedText } from "@/lib/i18n";
import { defineSourceText, defineText } from "@/lib/i18n";
import { useCallback, useEffect, useState } from "react";

import {
  archiveCollection as apiArchiveCollection,
  createCollection,
  listCollections,
  updateCollection as apiUpdateCollection,
} from "./api";
import type {
  AssetCollection,
  AssetKind,
  AssetQualityStatus,
  CollectionVisibility,
  Freshness,
  SortDirection,
  SortField,
} from "./api";

export type GroupBy =
  | "none"
  | "kind"
  | "source"
  | "ingest_date"
  | "owner"
  | "tag";

export const GROUP_BY_VALUES: readonly GroupBy[] = [
  "none",
  "kind",
  "source",
  "ingest_date",
  "owner",
  "tag",
] as const;

export const GROUP_BY_LABELS: Record<GroupBy, LocalizedText> = {
  none: defineText("None"),
  kind: defineText("Kind"),
  source: defineText("Source"),
  ingest_date: defineText("Ingest date"),
  owner: defineText("Owner"),
  tag: defineText("Tag"),
};

/** Shape persisted per saved view (now backed by the
 * ``asset_collections`` table on the server). The fields mirror the
 * URL params the workspace page reads, so applying a view is just a
 * set of ``setSearchParams`` calls. ``visibility`` is server-only
 * metadata; ``private`` views are visible only to the creator,
 * ``project`` views to every project member. */
export interface SavedView {
  id: string;
  name: string;
  kinds: AssetKind[];
  freshness: Freshness | null;
  qualityStatuses: AssetQualityStatus[];
  ownerId: string | null;
  tags: string[];
  includeArchived: boolean;
  allStrata: boolean;
  liveOnly: boolean;
  /** Entity-type names (mirrors the ``entity_type`` URL params). */
  entityTypes: string[];
  /** Serialized ``key:op:value`` entity property filters (mirrors the
   * ``prop`` URL params; see ``@/lib/propertyFilterParams``). */
  propFilters: string[];
  sort: SortField;
  direction: SortDirection;
  groupBy: GroupBy;
  visibility: CollectionVisibility;
}

/** The subset of SavedView a caller needs to provide when creating
 * one — id is server-assigned, visibility defaults to project. */
export type SavedViewDraft = Omit<SavedView, "id" | "visibility"> & {
  visibility?: CollectionVisibility;
};

const VALID_GROUP_BYS = new Set<GroupBy>(GROUP_BY_VALUES);

function coerceGroupBy(value: unknown): GroupBy {
  return typeof value === "string" && VALID_GROUP_BYS.has(value as GroupBy)
    ? (value as GroupBy)
    : "none";
}

function coerceQualityStatuses(value: unknown): AssetQualityStatus[] {
  return Array.isArray(value)
    ? value.filter((s): s is AssetQualityStatus => typeof s === "string")
    : [];
}

function coerceStrings(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((t): t is string => typeof t === "string")
    : [];
}

function coerceKinds(value: unknown): AssetKind[] {
  return Array.isArray(value)
    ? value.filter((k): k is AssetKind => typeof k === "string")
    : [];
}

/** Hydrate a SavedView from a server collection row. The server
 * stores the filter snapshot as a free-form JSONB blob; this is the
 * one place that reads it, so a future shape change only needs a
 * fixup here. */
function fromCollection(row: AssetCollection): SavedView {
  const fs = (row.filter_state ?? {}) as Record<string, unknown>;
  const direction = fs.direction === "asc" ? "asc" : "desc";
  return {
    id: row.id,
    name: row.name,
    kinds: coerceKinds(fs.kinds),
    freshness:
      fs.freshness === "fresh" ||
      fs.freshness === "recent" ||
      fs.freshness === "stale"
        ? fs.freshness
        : null,
    qualityStatuses: coerceQualityStatuses(fs.qualityStatuses),
    ownerId: typeof fs.ownerId === "string" ? fs.ownerId : null,
    tags: coerceStrings(fs.tags),
    includeArchived: fs.includeArchived === true,
    allStrata: fs.allStrata === true,
    liveOnly: fs.liveOnly === true,
    entityTypes: coerceStrings(fs.entityTypes),
    propFilters: coerceStrings(fs.propFilters),
    sort: typeof fs.sort === "string" ? (fs.sort as SortField) : "updated_at",
    direction,
    groupBy: coerceGroupBy(fs.groupBy),
    visibility: row.visibility,
  };
}

function toFilterState(view: SavedViewDraft): Record<string, unknown> {
  return {
    kinds: view.kinds,
    freshness: view.freshness,
    qualityStatuses: view.qualityStatuses,
    ownerId: view.ownerId,
    tags: view.tags,
    includeArchived: view.includeArchived,
    allStrata: view.allStrata,
    liveOnly: view.liveOnly,
    entityTypes: view.entityTypes,
    propFilters: view.propFilters,
    sort: view.sort,
    direction: view.direction,
    groupBy: view.groupBy,
  };
}

/** Per-project saved views, server-backed by ``asset_collections``. */
export function useSavedViews(
  projectId: string | undefined,
  { enabled = true }: { enabled?: boolean } = {},
) {
  const [views, setViews] = useState<SavedView[]>([]);
  const [loading, setLoading] = useState<boolean>(false);
  const [error, setError] = useState<string | null>(null);

  const refresh = useCallback(async () => {
    if (!projectId) {
      setViews([]);
      return;
    }
    setLoading(true);
    setError(null);
    try {
      const rows = await listCollections(projectId);
      setViews(rows.map(fromCollection));
    } catch (err) {
      setError(err instanceof Error ? err.message : defineSourceText("Failed to load views"));
    } finally {
      setLoading(false);
    }
  }, [projectId]);

  useEffect(() => {
    if (!enabled) {
      Promise.resolve().then(() => {
        setViews([]);
        setLoading(false);
      });
      return;
    }
    void refresh();
  }, [enabled, refresh]);

  const add = useCallback(
    async (draft: SavedViewDraft): Promise<SavedView> => {
      if (!projectId) {
        throw new Error(defineSourceText("No project selected"));
      }
      const row = await createCollection(projectId, {
        name: draft.name,
        visibility: draft.visibility ?? "project",
        filter_state: toFilterState(draft),
      });
      const created = fromCollection(row);
      setViews((current) => [...current, created]);
      return created;
    },
    [projectId],
  );

  const remove = useCallback(
    async (id: string) => {
      if (!projectId) return;
      await apiArchiveCollection(projectId, id);
      setViews((current) => current.filter((v) => v.id !== id));
    },
    [projectId],
  );

  const update = useCallback(
    async (id: string, patch: Partial<SavedViewDraft>): Promise<SavedView> => {
      if (!projectId) throw new Error(defineSourceText("No project selected"));
      const filterStateProvided =
        patch.kinds !== undefined ||
        patch.freshness !== undefined ||
        patch.qualityStatuses !== undefined ||
        patch.ownerId !== undefined ||
        patch.tags !== undefined ||
        patch.includeArchived !== undefined ||
        patch.allStrata !== undefined ||
        patch.liveOnly !== undefined ||
        patch.entityTypes !== undefined ||
        patch.propFilters !== undefined ||
        patch.sort !== undefined ||
        patch.direction !== undefined ||
        patch.groupBy !== undefined;
      const current = views.find((v) => v.id === id);
      const row = await apiUpdateCollection(projectId, id, {
        ...(patch.name !== undefined ? { name: patch.name } : {}),
        ...(patch.visibility !== undefined
          ? { visibility: patch.visibility }
          : {}),
        ...(filterStateProvided && current
          ? { filter_state: toFilterState({ ...current, ...patch }) }
          : {}),
      });
      const next = fromCollection(row);
      setViews((cur) => cur.map((v) => (v.id === id ? next : v)));
      return next;
    },
    [projectId, views],
  );

  return {
    views,
    loading,
    error,
    refresh,
    add,
    remove,
    update,
  };
}
