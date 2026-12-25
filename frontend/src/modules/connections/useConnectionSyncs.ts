import { useCallback, useEffect, useRef, useState } from "react";

import { defineSourceText } from "@/lib/i18n";
import {
  RUN_TERMINAL_STATUSES,
  getManagedPipelineRun,
} from "@/modules/pipelines/managedPipelineRunsApi";

export type ConnectionSync =
  | { phase: "running"; runId: string }
  | { phase: "failed"; message: string };

const POLL_MS = 3000;
/** Polls in a row that may fail (a dropped request) before the sync shows as failed. */
const MISSED_POLLS = 3;

function failure(reason: unknown): string {
  return reason instanceof Error
    ? reason.message
    : defineSourceText("The sync did not finish.");
}

/**
 * Follows pipeline runs started server-side after signing a login in again.
 * Uses a single interval across active runs, skips ticks while hidden or
 * already polling, and calls `onFinished` at most once per poll tick.
 */
export function useConnectionSyncs(onFinished: () => void) {
  const [syncs, setSyncs] = useState<Record<string, ConnectionSync>>({});
  const activeRuns = useRef<Set<string>>(new Set());
  const missed = useRef(new Map<string, number>());
  const polling = useRef(false);
  const finished = useRef(onFinished);
  finished.current = onFinished;
  const [hasActive, setHasActive] = useState(false);

  const followRuns = useCallback((runs: Map<string, string[]>) => {
    if (runs.size === 0) return;
    const entries: Array<[string, ConnectionSync]> = [];
    for (const [runId, connectionIds] of runs) {
      activeRuns.current.add(runId);
      for (const id of connectionIds) entries.push([id, { phase: "running", runId }]);
    }
    setSyncs((current) => ({ ...current, ...Object.fromEntries(entries) }));
    setHasActive(true);
  }, []);

  useEffect(() => {
    if (!hasActive) return;
    const controller = new AbortController();

    const tick = async () => {
      if (polling.current || document.hidden || activeRuns.current.size === 0) return;
      polling.current = true;
      const runIds = [...activeRuns.current];
      const succeeded = new Set<string>();
      const failed = new Map<string, string>();
      try {
        await Promise.all(
          runIds.map(async (runId) => {
            try {
              const run = await getManagedPipelineRun(runId, controller.signal);
              missed.current.delete(runId);
              if (!RUN_TERMINAL_STATUSES.has(run.status)) return;
              activeRuns.current.delete(runId);
              if (run.status === "succeeded") succeeded.add(runId);
              else failed.set(runId, defineSourceText("The sync did not finish."));
            } catch (reason: unknown) {
              if (controller.signal.aborted) return;
              const count = (missed.current.get(runId) ?? 0) + 1;
              missed.current.set(runId, count);
              if (count >= MISSED_POLLS) {
                activeRuns.current.delete(runId);
                missed.current.delete(runId);
                failed.set(runId, failure(reason));
              }
            }
          }),
        );
        if (controller.signal.aborted) return;
        if (succeeded.size > 0 || failed.size > 0) {
          setSyncs((current) => {
            const next: Record<string, ConnectionSync> = {};
            for (const [id, sync] of Object.entries(current)) {
              if (sync.phase !== "running") {
                next[id] = sync;
                continue;
              }
              if (succeeded.has(sync.runId)) continue;
              const err = failed.get(sync.runId);
              next[id] = err ? { phase: "failed", message: err } : sync;
            }
            return next;
          });
          if (activeRuns.current.size === 0) setHasActive(false);
          finished.current();
        }
      } finally {
        polling.current = false;
      }
    };

    const timer = window.setInterval(() => void tick(), POLL_MS);
    return () => {
      controller.abort();
      window.clearInterval(timer);
      polling.current = false;
    };
  }, [hasActive]);

  return { syncs, followRuns };
}
