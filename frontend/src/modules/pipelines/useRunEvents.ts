import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { defineSourceText } from "@/lib/i18n";

import { listPipelineRunEvents, type ManagedPipelineRunEventRead } from "./api";

/** The most events one read returns; the events endpoint caps at this. */
export const RUN_EVENT_LIMIT = 2000;

export interface RunEventsState {
  /** Null until the first read lands. Oldest first. */
  events: ManagedPipelineRunEventRead[] | null;
  error: string | null;
  /** True when the run has events older than the first one shown. */
  hasEarlier: boolean;
  loadingEarlier: boolean;
  /** Read the page of events before the first one shown. */
  loadEarlier: () => void;
}

interface Log {
  /** Null until the first read lands. Oldest first. */
  events: ManagedPipelineRunEventRead[] | null;
  /** Whether earlier pages were read; polls then extend the log, not replace it. */
  pagedBack: boolean;
  hasEarlier: boolean;
  error: string | null;
}

const EMPTY_LOG: Log = { events: null, pagedBack: false, hasEarlier: false, error: null };

/**
 * A run's persisted events, polled while the run is live. Each read returns
 * the newest page, so the log always reaches the run's current state; earlier
 * events load a page at a time on request. A poll that returns the same events
 * keeps the previous array so readers do not re-render. ``nodeKey`` reads one
 * step's events, so a busy step cannot crowd the others off the page.
 */
export function useRunEvents(
  runId: string,
  {
    terminal,
    limit,
    intervalMs,
    enabled = true,
    nodeKey,
  }: {
    terminal: boolean;
    limit: number;
    intervalMs: number;
    enabled?: boolean;
    nodeKey?: string;
  },
): RunEventsState {
  const [log, setLog] = useState<Log>(EMPTY_LOG);
  const [loadingEarlier, setLoadingEarlier] = useState(false);
  const logRef = useRef(log);
  logRef.current = log;
  const loadingRef = useRef(false);

  useEffect(() => {
    setLog(EMPTY_LOG);
  }, [nodeKey, runId]);

  useEffect(() => {
    if (!enabled) return;
    let cancelled = false;
    let timer: number | null = null;
    const load = async () => {
      try {
        const rows = await listPipelineRunEvents(runId, { limit, nodeKey });
        if (cancelled) return;
        setLog((previous) => {
          // Once earlier pages are shown, keep every event already read: the
          // newest page moves on as a live run writes, and replacing it would
          // leave a gap between the pages.
          const events =
            previous.pagedBack && previous.events !== null
              ? appendNewer(previous.events, rows)
              : rows;
          if (previous.error === null && sameEvents(previous.events, events)) return previous;
          return {
            ...previous,
            events,
            hasEarlier: previous.pagedBack ? previous.hasEarlier : rows.length >= limit,
            error: null,
          };
        });
      } catch (err) {
        if (cancelled) return;
        setLog((previous) => ({ ...previous, error: readError(err) }));
      }
    };
    void load();
    if (!terminal) timer = window.setInterval(() => void load(), intervalMs);
    return () => {
      cancelled = true;
      if (timer !== null) window.clearInterval(timer);
    };
  }, [enabled, intervalMs, limit, nodeKey, runId, terminal]);

  const loadEarlier = useCallback(() => {
    const oldest = logRef.current.events?.[0];
    if (!oldest || loadingRef.current) return;
    loadingRef.current = true;
    setLoadingEarlier(true);
    listPipelineRunEvents(runId, { limit, nodeKey, before: oldest.id })
      .then((rows) => {
        setLog((previous) => ({
          events: [...rows, ...(previous.events ?? [])],
          pagedBack: true,
          hasEarlier: rows.length >= limit,
          error: null,
        }));
      })
      .catch((err: unknown) => {
        setLog((previous) => ({ ...previous, error: readError(err) }));
      })
      .finally(() => {
        loadingRef.current = false;
        setLoadingEarlier(false);
      });
  }, [limit, nodeKey, runId]);

  return useMemo(
    () => ({
      events: log.events,
      error: log.error,
      hasEarlier: log.hasEarlier,
      loadingEarlier,
      loadEarlier,
    }),
    [loadEarlier, loadingEarlier, log.error, log.events, log.hasEarlier],
  );
}

function readError(err: unknown): string {
  return err instanceof Error ? err.message : defineSourceText("Failed to load run events");
}

/**
 * Add the events a poll read after the last one already shown. Events are
 * append-only, so everything after that event in the new page is new; when a
 * poll lands more than a page later it has no overlap, and all of it is new.
 */
function appendNewer(
  shown: ManagedPipelineRunEventRead[],
  page: ManagedPipelineRunEventRead[],
): ManagedPipelineRunEventRead[] {
  const lastId = shown[shown.length - 1]?.id;
  const overlap = page.findIndex((event) => event.id === lastId);
  const fresh = overlap === -1 ? page : page.slice(overlap + 1);
  return fresh.length === 0 ? shown : [...shown, ...fresh];
}

/** Events are append-only, so the count and the newest id identify a read. */
function sameEvents(
  previous: ManagedPipelineRunEventRead[] | null,
  next: ManagedPipelineRunEventRead[],
): boolean {
  return (
    previous !== null &&
    previous.length === next.length &&
    previous[previous.length - 1]?.id === next[next.length - 1]?.id
  );
}
