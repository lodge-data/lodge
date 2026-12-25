import { useCallback, useEffect, useState } from "react";
import { toast } from "sonner";
import { serializePropertyFilterParams } from "@/lib/propertyFilterParams";
import {
  fetchProjectWorkspace,
  type AssetKind,
  type SortDirection,
  type SortField,
} from "@/modules/workspace/api";
import { selectionKey } from "@/modules/workspace/format";
import type { WorkspaceFilters } from "@/modules/workspace/FilterBar";
import {
  PAGE_SIZE,
  type LoadState,
} from "@/modules/workspace/projectWorkspaceState";
import { defineSourceText, useI18n } from "@/lib/i18n";

export function useProjectWorkspaceData({
  projectId,
  effectiveKinds,
  filters,
  queryText,
  sort,
  direction,
  onFirstPageLoad,
}: {
  projectId: string | undefined;
  effectiveKinds: AssetKind[] | undefined;
  filters: WorkspaceFilters;
  queryText: string;
  sort: SortField;
  direction: SortDirection;
  onFirstPageLoad: () => void;
}) {
  const { t: i18nT } = useI18n();
  const [state, setState] = useState<LoadState>({ status: "loading" });
  const [reloadKey, setReloadKey] = useState(0);
  const [loadingMore, setLoadingMore] = useState(false);

  useEffect(() => {
    if (!projectId) return;
    let cancelled = false;
    // Preserve the existing page behavior: show a loading state for the first
    // fetch and a refreshing marker for later refetches before the request
    // resolves.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setState((current) =>
      current.status === "ready"
        ? { ...current, refreshing: true }
        : { status: "loading" },
    );
    onFirstPageLoad();
    const propParams = serializePropertyFilterParams(filters.propertyFilters);
    fetchProjectWorkspace(projectId, {
      kind: effectiveKinds ? effectiveKinds.slice() : undefined,
      freshness: filters.freshness ?? undefined,
      quality_status: filters.qualityStatuses.length
        ? filters.qualityStatuses.slice()
        : undefined,
      owner_id: filters.ownerId ?? undefined,
      tag: filters.tags.length ? filters.tags.slice() : undefined,
      entity_type: filters.entityTypes.length
        ? filters.entityTypes.slice()
        : undefined,
      prop: propParams.length ? propParams : undefined,
      q: queryText || undefined,
      include_archived: filters.includeArchived || undefined,
      show_all_strata: filters.allStrata || undefined,
      live_only: filters.liveOnly || undefined,
      sort,
      direction,
      limit: PAGE_SIZE,
      offset: 0,
      include_total: false,
      include_facets: false,
      include_tag_facets: false,
    })
      .then((data) => {
        if (cancelled) return;
        setState({
          status: "ready",
          data,
          assets: data.assets,
          refreshing: false,
        });
      })
      .catch((err) => {
        if (cancelled) return;
        if (err instanceof DOMException && err.name === "AbortError") return;
        const message =
          err instanceof Error ? err.message : defineSourceText("Failed to load workspace");
        setState((current) => {
          if (current.status === "ready") {
            return { ...current, refreshing: false };
          }
          return {
            status: "error",
            message,
          };
        });
      });
    return () => {
      cancelled = true;
    };
  }, [
    projectId,
    reloadKey,
    effectiveKinds,
    filters.freshness,
    filters.qualityStatuses,
    filters.ownerId,
    filters.tags,
    filters.includeArchived,
    filters.liveOnly,
    filters.allStrata,
    filters.entityTypes,
    filters.propertyFilters,
    queryText,
    sort,
    direction,
    onFirstPageLoad,
  ]);

  const fetchNextPage = useCallback(() => {
    if (!projectId) return;
    if (state.status !== "ready") return;
    if (loadingMore) return;
    if (state.assets.length >= state.data.total) return;
    setLoadingMore(true);
    const offset = state.assets.length;
    const ctrl = new AbortController();
    const propParams = serializePropertyFilterParams(filters.propertyFilters);
    fetchProjectWorkspace(projectId, {
      kind: effectiveKinds ? effectiveKinds.slice() : undefined,
      freshness: filters.freshness ?? undefined,
      quality_status: filters.qualityStatuses.length
        ? filters.qualityStatuses.slice()
        : undefined,
      owner_id: filters.ownerId ?? undefined,
      tag: filters.tags.length ? filters.tags.slice() : undefined,
      entity_type: filters.entityTypes.length
        ? filters.entityTypes.slice()
        : undefined,
      prop: propParams.length ? propParams : undefined,
      q: queryText || undefined,
      include_archived: filters.includeArchived || undefined,
      show_all_strata: filters.allStrata || undefined,
      live_only: filters.liveOnly || undefined,
      sort,
      direction,
      limit: PAGE_SIZE,
      offset,
      include_total: false,
      include_facets: false,
      include_tag_facets: false,
      signal: ctrl.signal,
    })
      .then((data) => {
        setState((prev) => {
          if (prev.status !== "ready") return prev;
          const seen = new Set(prev.assets.map(selectionKey));
          const merged = [
            ...prev.assets,
            ...data.assets.filter((a) => !seen.has(selectionKey(a))),
          ];
          return {
            status: "ready",
            data: {
              ...data,
              total: prev.data.total_exact ? prev.data.total : data.total,
              total_exact: prev.data.total_exact ? true : data.total_exact,
              facets: prev.data.facets,
              tag_facets: prev.data.tag_facets,
            },
            assets: merged,
            refreshing: false,
          };
        });
      })
      .catch((err) => {
        if (err instanceof DOMException && err.name === "AbortError") return;
        toast.error(
          err instanceof Error
            ? err.message
            : i18nT("Failed to load more results"),
        );
      })
      .finally(() => setLoadingMore(false));
  }, [projectId, state, loadingMore, filters.propertyFilters, filters.freshness, filters.qualityStatuses, filters.ownerId, filters.tags, filters.entityTypes, filters.includeArchived, filters.allStrata, filters.liveOnly, effectiveKinds, queryText, sort, direction, i18nT]);

  const reload = useCallback(() => setReloadKey((k) => k + 1), []);

  return { state, setState, loadingMore, fetchNextPage, reload };
}
