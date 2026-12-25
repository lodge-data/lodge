import { useCallback, useEffect, useRef, useState } from "react";
import { apiContextScope, apiReadScope } from "@/api/readScope";
import { ApiRequestError } from "@/api/response";
import { cachedLibraryPage, rememberLibraryPage } from "./libraryReadCache";
import { itemKey } from "./selection";
import {
  libraryApi,
  type ChildrenPage,
  type ItemList,
  type FolderOut,
  type LibraryItem,
  type ListQuery,
  type SearchQuery,
} from "./api";

// A refusal means the person may no longer see this listing: drop the rows
// already shown rather than keep a view the server now denies.
export const isRefusal = (cause: unknown) =>
  cause instanceof ApiRequestError && [401, 403, 404].includes(cause.status);

// The server pages overlap when rows shift between reads; keep the first copy.
const appendNew = (previous: LibraryItem[], next: LibraryItem[]) => {
  const known = new Set(previous.map(itemKey));
  return [...previous, ...next.filter((item) => !known.has(itemKey(item)))];
};

export type LibraryView =
  "folder" | "shared" | "recent" | "starred" | "trash" | "apps";

export function useLibraryData({
  projectId,
  folderId,
  view,
  search,
  sort,
  direction,
}: {
  projectId: string | undefined;
  folderId: string;
  view: LibraryView;
  search: SearchQuery;
  sort: ListQuery["sort"];
  direction: ListQuery["direction"];
}) {
  const queryKey = JSON.stringify([
    apiContextScope(),
    projectId,
    folderId,
    view,
    search,
    sort,
    direction,
  ]);
  // Writes invalidate reusable pages. They must not unmount the clicked row
  // between pointer clicks in an already open list.
  const cached = cachedLibraryPage(`${apiReadScope()}:${queryKey}`);
  const [items, setItems] = useState<LibraryItem[]>(cached?.items ?? []);
  const [folder, setFolder] = useState<FolderOut | null>(
    cached && "folder" in cached ? (cached.folder ?? null) : null,
  );
  const [loading, setLoading] = useState(!cached);
  const [loadingMore, setLoadingMore] = useState(false);
  const [hasMore, setHasMore] = useState(cached?.has_more ?? false);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  const [pageKey, setPageKey] = useState(queryKey);
  const controller = useRef<AbortController | null>(null);
  const morePending = useRef(false);
  const firstPending = useRef(false);
  const nextOffset = useRef(0);
  const shownKey = useRef<string | null>(null);
  const searchKey = JSON.stringify(search);

  const request = useCallback(
    async (
      offset: number,
      signal: AbortSignal,
      limit = 100,
    ): Promise<ChildrenPage | ItemList | null> => {
      if (!projectId) return null;
      const filters = JSON.parse(searchKey) as SearchQuery;
      if (view === "apps")
        return libraryApi.search(
          projectId,
          {
            ...filters,
            sort,
            direction,
            kind: ["app_workspace"],
            folder_id: folderId,
            offset,
            limit,
          },
          signal,
        );
      if (
        filters.q.trim() ||
        filters.kind?.length ||
        filters.owner_id ||
        filters.modified_after ||
        filters.modified_before
      ) {
        return libraryApi.search(
          projectId,
          { ...filters, sort, direction, offset, limit },
          signal,
        );
      }
      if (view === "folder")
        return libraryApi.children(
          projectId,
          folderId,
          { sort, direction, limit, offset },
          signal,
        );
      if (view === "trash")
        return libraryApi.listTrash(projectId, { offset, limit });
      if (view === "starred")
        return libraryApi.starred(projectId, { offset, limit });
      if (view === "shared")
        return libraryApi.shared(projectId, { offset, limit });
      return libraryApi.recent(projectId, { offset, limit });
    },
    [projectId, folderId, view, searchKey, sort, direction],
  );

  // Re-reads everything up to ``end`` (the span already on screen) in pages
  // as large as the server allows, so an in-place refresh keeps what was
  // loaded without one round trip per 100 rows.
  const readSpan = useCallback(
    async (end: number, signal: AbortSignal) => {
      const size = Math.min(Math.max(end, 100), 500);
      let page = await request(0, signal, size);
      if (!page) return null;
      const first = page;
      let items = page.items;
      while (page.has_more && page.offset + page.limit < end) {
        if (signal.aborted) return null;
        const next = await request(page.offset + page.limit, signal, size);
        if (!next) break;
        items = appendNew(items, next.items);
        page = next;
      }
      return { first, last: page, items };
    },
    [request],
  );

  useEffect(() => {
    const abort = new AbortController();
    controller.current = abort;
    firstPending.current = true;
    morePending.current = false;
    setLoadingMore(false);
    setPageKey(queryKey);
    setError("");
    const cacheKey = `${apiReadScope()}:${queryKey}`;
    // A write refreshes the open list in place: its rows stay on screen
    // while every loaded page is re-read, so nothing blanks or jumps.
    const inPlace = shownKey.current === queryKey;
    shownKey.current = queryKey;
    if (!inPlace) {
      const recent = revision === 0 ? cachedLibraryPage(cacheKey) : null;
      setLoading(!recent);
      setItems(recent?.items ?? []);
      setFolder(
        recent && "folder" in recent ? (recent as ChildrenPage).folder : null,
      );
      setHasMore(recent?.has_more ?? false);
      nextOffset.current = 0;
    }
    const end = nextOffset.current;
    const timer = setTimeout(
      () => {
        void readSpan(end, abort.signal)
          .then((span) => {
            if (abort.signal.aborted || !span) return;
            setItems(span.items);
            nextOffset.current = span.last.offset + span.last.limit;
            rememberLibraryPage(cacheKey, span.first);
            setHasMore(span.last.has_more);
            if ("folder" in span.first)
              setFolder((span.first as ChildrenPage).folder);
          })
          .catch((cause: unknown) => {
            if (abort.signal.aborted) return;
            setError(String(cause));
            if (inPlace && !isRefusal(cause)) return;
            setItems([]);
            setHasMore(false);
          })
          .finally(() => {
            if (!abort.signal.aborted) {
              firstPending.current = false;
              setLoading(false);
            }
          });
      },
      !inPlace && search.q.trim() ? 180 : 0,
    );
    return () => {
      clearTimeout(timer);
      abort.abort();
    };
  }, [readSpan, revision, search.q, queryKey]);

  const loadMore = useCallback(() => {
    const abort = controller.current;
    if (
      !abort ||
      abort.signal.aborted ||
      loading ||
      firstPending.current ||
      pageKey !== queryKey ||
      !hasMore ||
      morePending.current
    )
      return;
    morePending.current = true;
    setLoadingMore(true);
    setError("");
    void request(nextOffset.current, abort.signal)
      .then((page) => {
        if (abort.signal.aborted || !page) return;
        nextOffset.current = page.offset + page.limit;
        setItems((previous) => appendNew(previous, page.items));
        setHasMore(page.has_more);
      })
      .catch((cause: unknown) => {
        if (!abort.signal.aborted) setError(String(cause));
      })
      .finally(() => {
        if (!abort.signal.aborted) {
          morePending.current = false;
          setLoadingMore(false);
        }
      });
  }, [request, hasMore, loading, pageKey, queryKey]);

  return {
    items: pageKey === queryKey ? items : (cached?.items ?? []),
    folder:
      pageKey === queryKey
        ? folder
        : cached && "folder" in cached
          ? (cached as ChildrenPage).folder
          : null,
    loading: pageKey === queryKey ? loading : !cached,
    loadingMore,
    hasMore,
    error,
    loadMore,
    refresh: () => setRevision((value) => value + 1),
  };
}
