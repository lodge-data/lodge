import { useCallback, useEffect, useRef, useState } from "react";
import {
  fetchProjectWorkspace,
  type AssetDescriptor,
  type SortField,
} from "@/modules/workspace/api";
import { apiContextScope } from "@/api/readScope";
import { defineSourceText } from "@/lib/i18n";

export function useDataRecords(
  projectId: string,
  type: string,
  query: string,
  sort: SortField,
  refreshToken: string | number = 0,
  direction: "asc" | "desc" = sort === "name" ? "asc" : "desc",
) {
  // Context scope, not read scope: any unrelated write on the page bumps the
  // read scope, and re-keying on it reloads a list that just finished loading.
  // Deliberate refreshes arrive through refreshToken.
  const key = JSON.stringify([
    apiContextScope(),
    projectId,
    type,
    query,
    sort,
    direction,
  ]);
  const [page, setPage] = useState({
    key,
    records: [] as AssetDescriptor[],
    loading: true,
    more: false,
    hasMore: false,
    error: "",
  });
  const [revision, setRevision] = useState(0);
  const request = useRef<AbortController | null>(null);
  const pending = useRef(false);
  const offset = useRef(0);
  const read = useCallback(
    (start: number, signal: AbortSignal) =>
      fetchProjectWorkspace(projectId, {
        kind: ["entity"],
        entity_type: type ? [type] : undefined,
        q: query,
        sort,
        direction,
        limit: 100,
        offset: start,
        show_all_strata: true,
        include_total: false,
        include_facets: false,
        include_tag_facets: false,
        include_asset_details: false,
        include_avatars: true,
        include_thumbnails: false,
        include_live: false,
        signal,
      }),
    [projectId, type, query, sort, direction],
  );
  useEffect(() => {
    const controller = new AbortController();
    request.current = controller;
    pending.current = true;
    offset.current = 0;
    setPage({
      key,
      records: [],
      loading: true,
      more: false,
      hasMore: false,
      error: "",
    });
    const timer = setTimeout(
      () => {
        void read(0, controller.signal)
          .then((result) => {
            if (controller.signal.aborted) return;
            offset.current = result.offset + result.limit;
            setPage({
              key,
              records: result.assets,
              loading: false,
              more: false,
              hasMore: result.assets.length === result.limit,
              error: "",
            });
          })
          .catch((cause) => {
            if (!controller.signal.aborted)
              setPage((previous) => ({
                ...previous,
                loading: false,
                error:
                  cause instanceof Error
                    ? cause.message
                    : defineSourceText("Could not load items"),
              }));
          })
          .finally(() => {
            if (!controller.signal.aborted) pending.current = false;
          });
      },
      query ? 180 : 0,
    );
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [key, read, query, revision, refreshToken]);
  const refresh = useCallback(() => setRevision((value) => value + 1), []);
  const loadMore = useCallback(() => {
    const controller = request.current;
    if (!controller || controller.signal.aborted || pending.current) return;
    if (!offset.current) {
      refresh();
      return;
    }
    pending.current = true;
    setPage((previous) => ({ ...previous, more: true, error: "" }));
    void read(offset.current, controller.signal)
      .then((result) => {
        if (controller.signal.aborted) return;
        offset.current = result.offset + result.limit;
        setPage((previous) => {
          const known = new Set(previous.records.map((record) => record.id));
          return {
            ...previous,
            records: [
              ...previous.records,
              ...result.assets.filter((record) => !known.has(record.id)),
            ],
            hasMore: result.assets.length === result.limit,
          };
        });
      })
      .catch((cause) => {
        if (!controller.signal.aborted)
          setPage((previous) => ({
            ...previous,
            error:
              cause instanceof Error
                ? cause.message
                : defineSourceText("Could not load more items"),
          }));
      })
      .finally(() => {
        if (!controller.signal.aborted) {
          pending.current = false;
          setPage((previous) => ({ ...previous, more: false }));
        }
      });
  }, [read, refresh]);
  const current =
    page.key === key
      ? page
      : { records: [], loading: true, more: false, hasMore: false, error: "" };
  return {
    records: current.records,
    loading: current.loading,
    loadingMore: current.more,
    hasMore: current.hasMore,
    error: current.error,
    loadMore,
    refresh,
  };
}
