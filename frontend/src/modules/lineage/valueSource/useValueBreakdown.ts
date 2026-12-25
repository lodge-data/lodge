import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useDebounced } from "@/hooks/useDebounced";
import { useLatest } from "@/hooks/useLatest";
import { failed, isAbort } from "./useValueSource";
import type { AggregateHow, ValueRef } from "./valueMenuRequest";
import {
  breakdownBody,
  compactRefs,
  type BreakdownRecord,
  type BreakdownSort,
  type BreakdownStep,
  type ReadBreakdown,
  type ValueBreakdown,
} from "./valueBreakdownApi";

/** Records per read: the menu's first screen, and each "Show more". */
export const BREAKDOWN_PAGE = 25;
/** How long typing pauses before a search is read. */
const SEARCH_PAUSE_MS = 250;

/** A failed read, as the menu's other panels show one. */
export type BreakdownFailure = ReturnType<typeof failed>;

export type BreakdownState =
  | { status: "loading" }
  | { status: "ready"; data: ValueBreakdown; items: BreakdownRecord[]; refreshing: boolean }
  | BreakdownFailure;

/**
 * A derived value's breakdown, read a page at a time as the viewer. Each
 * change of path, search or order reads the first page again and keeps the
 * last answer on screen until it arrives; "Show more" appends the next page
 * of the same query. Every grouping and count is the server's, over all
 * inputs, never a client-side guess from the records loaded so far.
 */
export function useValueBreakdown(
  refs: readonly ValueRef[],
  how: AggregateHow | undefined,
  read: ReadBreakdown,
  options: { pageSize?: number; initialPath?: readonly BreakdownStep[] } = {},
) {
  const pageSize = options.pageSize ?? BREAKDOWN_PAGE;
  const compact = useMemo(() => compactRefs(refs), [refs]);
  const [path, setPath] = useState<BreakdownStep[]>(() => [...(options.initialPath ?? [])]);
  const [search, setSearch] = useState("");
  const [sort, setSort] = useState<BreakdownSort>("impact");
  const [order, setOrder] = useState<"asc" | "desc">("desc");
  const [attempt, setAttempt] = useState(0);
  const settledSearch = useDebounced(search, SEARCH_PAUSE_MS);
  const [state, setState] = useState<BreakdownState>({ status: "loading" });
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreFailure, setMoreFailure] = useState<BreakdownFailure | null>(null);
  const readRef = useLatest(read);
  const moreAbort = useRef<AbortController | null>(null);

  const query = useMemo(
    () => ({ path, search: settledSearch, sort, order, limit: pageSize }),
    [path, settledSearch, sort, order, pageSize],
  );

  useEffect(() => {
    const abort = new AbortController();
    moreAbort.current?.abort();
    setLoadingMore(false);
    setMoreFailure(null);
    setState((current) => (current.status === "ready" ? { ...current, refreshing: true } : { status: "loading" }));
    readRef
      .current(breakdownBody(compact, how, { ...query, offset: 0 }), abort.signal)
      .then(
        (data) => {
          if (!abort.signal.aborted) {
            setState({ status: "ready", data, items: data.records.items, refreshing: false });
          }
        },
        (error: unknown) => {
          if (!isAbort(error) && !abort.signal.aborted) setState(failed(error));
        },
      );
    return () => abort.abort();
  }, [compact, how, query, readRef, attempt]);

  const loadMore = useCallback(() => {
    if (state.status !== "ready" || !state.data.records.has_more || loadingMore) return;
    const abort = new AbortController();
    moreAbort.current = abort;
    setLoadingMore(true);
    setMoreFailure(null);
    readRef
      .current(breakdownBody(compact, how, { ...query, offset: state.items.length }), abort.signal)
      .then(
        (data) => {
          if (abort.signal.aborted) return;
          setState((current) =>
            current.status === "ready"
              ? {
                  ...current,
                  data: { ...current.data, records: data.records },
                  items: [...current.items, ...data.records.items],
                }
              : current,
          );
          setLoadingMore(false);
        },
        (error: unknown) => {
          if (isAbort(error) || abort.signal.aborted) return;
          setMoreFailure(failed(error));
          setLoadingMore(false);
        },
      );
  }, [compact, how, query, readRef, state, loadingMore]);

  useEffect(() => () => moreAbort.current?.abort(), []);

  const drill = useCallback((step: BreakdownStep) => {
    setPath((current) => [...current, step]);
    setSearch("");
  }, []);
  /** Back to ``depth`` steps of the path: 0 is every input. */
  const backTo = useCallback((depth: number) => {
    setPath((current) => current.slice(0, Math.max(0, depth)));
    setSearch("");
  }, []);
  const orderBy = useCallback((next: BreakdownSort, nextOrder?: "asc" | "desc") => {
    setSort(next);
    setOrder(nextOrder ?? (next === "name" ? "asc" : "desc"));
  }, []);
  const retry = useCallback(() => setAttempt((current) => current + 1), []);

  return {
    state,
    path,
    drill,
    backTo,
    search,
    setSearch,
    sort,
    order,
    orderBy,
    loadMore,
    loadingMore,
    moreFailure,
    retry,
  };
}

export type ValueBreakdownControls = ReturnType<typeof useValueBreakdown>;
