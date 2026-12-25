import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { ApiRequestError, extractErrorMessage } from "@/api/response";
import {
  fetchRowOrigin,
  rowSelectorKey,
  type RowOriginSourceRow,
  type RowOrigin,
  type RowSelector,
} from "./rowOriginApi";
import { buildTrails, type HopLoad, type TrailPath } from "./trailModel";

function failure(error: unknown): HopLoad {
  return {
    status: "error",
    message: extractErrorMessage(error, String(error)),
    missing:
      error instanceof ApiRequestError &&
      (error.status === 404 || error.status === 410),
  };
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

export interface SourceTrail {
  paths: TrailPath[];
  refreshing: boolean;
  /** Open every source row of a row past the automatic limit. */
  open: (hopKey: string) => void;
  /** Read the next page of a row's source rows. */
  loadMore: (hopKey: string) => void;
  /** Rows whose next page is being read. */
  loadingMore: ReadonlySet<string>;
}

/**
 * Walks each root row back through the rows it was built from, reading one
 * row at a time as the trail reaches it. Reads are kept for as long as the
 * roots stay the same; new roots start over.
 */
export function useSourceTrail(roots: readonly RowSelector[]): SourceTrail {
  const rootsKey = roots.map(rowSelectorKey).join(",");
  const [loads, setLoads] = useState<ReadonlyMap<string, HopLoad>>(
    () => new Map(),
  );
  const [morePages, setMorePages] = useState<
    ReadonlyMap<string, RowOriginSourceRow[]>
  >(() => new Map());
  const [opened, setOpened] = useState<ReadonlySet<string>>(() => new Set());
  const [loadingMore, setLoadingMore] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const [refreshing, setRefreshing] = useState(false);
  const requested = useRef(new Set<string>());
  const versions = useRef(new Map<string, string | null>());
  const selectors = useRef(new Map<string, RowSelector>());
  const abort = useRef(new AbortController());

  useEffect(() => {
    abort.current.abort();
    abort.current = new AbortController();
    requested.current = new Set();
    selectors.current = new Map();
    versions.current = new Map();
    setLoads(new Map());
    setMorePages(new Map());
    setOpened(new Set());
    setLoadingMore(new Set());
    setRefreshing(false);
    return () => abort.current.abort();
  }, [rootsKey]);

  const accept = useCallback((key: string, data: RowOrigin) => {
    if (
      versions.current.has(key) &&
      versions.current.get(key) !== data.transaction_id
    ) {
      setMorePages((current) => {
        const next = new Map(current);
        next.delete(key);
        return next;
      });
    }
    versions.current.set(key, data.transaction_id);
    setLoads((current) => new Map(current).set(key, { status: "ready", data }));
  }, []);

  const { paths, toRead } = useMemo(
    () => buildTrails(roots, { loads, morePages, opened }),
    // rootsKey names the roots; the array itself may be rebuilt each render.
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [rootsKey, loads, morePages, opened],
  );

  useEffect(() => {
    const signal = abort.current.signal;
    for (const selector of toRead) {
      const key = rowSelectorKey(selector);
      if (requested.current.has(key)) continue;
      requested.current.add(key);
      selectors.current.set(key, selector);
      fetchRowOrigin(selector, 0, signal).then(
        (data) => {
          if (!signal.aborted) accept(key, data);
        },
        (error) => {
          if (isAbort(error) || signal.aborted) return;
          setLoads((current) => new Map(current).set(key, failure(error)));
        },
      );
    }
  }, [toRead, accept]);

  // Recheck freshness while the inspector is visible without discarding its
  // expanded paths or changing a citation's pinned version.
  useEffect(() => {
    let inFlight = false;
    const refresh = async () => {
      if (
        inFlight || selectors.current.size === 0 || document.visibilityState === "hidden"
      ) return;
      inFlight = true;
      const signal = abort.current.signal;
      setRefreshing(true);
      try {
        await Promise.all(
          [...selectors.current.entries()].map(async ([key, selector]) => {
            try {
              const data = await fetchRowOrigin(selector, 0, signal);
              if (!signal.aborted) accept(key, data);
            } catch (error) {
              if (!signal.aborted && !isAbort(error))
                setLoads((current) =>
                  new Map(current).set(key, failure(error)),
                );
            }
          }),
        );
      } finally {
        inFlight = false;
        if (!signal.aborted) setRefreshing(false);
      }
    };
    const timer = window.setInterval(() => void refresh(), 60_000);
    window.addEventListener("focus", refresh);
    return () => {
      window.clearInterval(timer);
      window.removeEventListener("focus", refresh);
    };
  }, [rootsKey, accept]);

  const open = useCallback((hopKey: string) => {
    setOpened((current) => new Set(current).add(hopKey));
  }, []);

  const loadMore = useCallback(
    (hopKey: string) => {
      const load = loads.get(hopKey);
      const selector = selectors.current.get(hopKey);
      if (load?.status !== "ready" || !selector || loadingMore.has(hopKey))
        return;
      const offset =
        (load.data.sources?.rows.length ?? 0) +
        (morePages.get(hopKey)?.length ?? 0);
      const signal = abort.current.signal;
      setLoadingMore((current) => new Set(current).add(hopKey));
      const done = () =>
        setLoadingMore((current) => {
          const next = new Set(current);
          next.delete(hopKey);
          return next;
        });
      const version = load.data.transaction_id;
      fetchRowOrigin(
        { ...selector, transactionId: version },
        offset,
        signal,
      ).then(
        (page) => {
          if (signal.aborted) return;
          if (versions.current.get(hopKey) !== version) {
            done();
            return;
          }
          setMorePages((current) =>
            new Map(current).set(hopKey, [
              ...(current.get(hopKey) ?? []),
              ...(page.sources?.rows ?? []),
            ]),
          );
          setOpened((current) => new Set(current).add(hopKey));
          done();
        },
        (error) => {
          if (isAbort(error) || signal.aborted) return;
          setLoads((current) => new Map(current).set(hopKey, failure(error)));
          done();
        },
      );
    },
    [loads, loadingMore, morePages],
  );

  return { paths, refreshing, open, loadMore, loadingMore };
}
