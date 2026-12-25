import { useEffect, useRef } from "react";

import { useSurfaceActive } from "@/components/ui/surface-activity";

import {
  listManagedPipelineRuns,
  RUN_TERMINAL_STATUSES,
  type ManagedPipelineRunRead,
} from "@/modules/pipelines/api";

const RUN_POLL_INTERVAL_MS = 2_000;
/** Idle cadence while the automation is ACTIVE: webhook/schedule runs start
 * outside this page, so without a baseline poll they never appear until a
 * manual reload. */
const IDLE_POLL_INTERVAL_MS = 10_000;

export function useManagedPipelineRunPolling({
  definitionId,
  triggersEnabled,
  latestRunId,
  latestRunStatus,
  onRuns,
}: {
  definitionId: string | null;
  triggersEnabled: boolean;
  latestRunId: string | null;
  latestRunStatus: string | null;
  onRuns: (runs: ManagedPipelineRunRead[]) => void;
}) {
  const surfaceActive = useSurfaceActive();
  const wasInactive = useRef(false);
  const runInFlight =
    latestRunStatus !== null && !RUN_TERMINAL_STATUSES.has(latestRunStatus);

  useEffect(() => {
    if (!surfaceActive) {
      wasInactive.current = true;
      return;
    }
    const resumed = wasInactive.current;
    wasInactive.current = false;
    if (!definitionId) return;
    // Fast-poll while a known run is in flight; slow-poll while the
    // automation is live (external triggers can start runs at any moment).
    // Draft automations with no active run need only a refresh on return.
    const periodic = runInFlight || triggersEnabled;
    if (!periodic && !resumed) return;

    let cancelled = false;
    let polling = false;
    let reportedFailure = false;
    const poll = () => {
      if (polling || (!runInFlight && document.visibilityState === "hidden")) return;
      polling = true;
      void listManagedPipelineRuns({
        definitionId,
        limit: 50,
        includeDetails: false,
      })
        .then((runs) => {
          reportedFailure = false;
          if (!cancelled) onRuns(runs);
        })
        .catch((exc: unknown) => {
          if (!cancelled && !reportedFailure) {
            reportedFailure = true;
            console.warn("Failed to refresh pipeline runs", exc);
          }
        })
        .finally(() => {
          polling = false;
        });
    };
    const intervalId = periodic
      ? window.setInterval(
          poll,
          runInFlight ? RUN_POLL_INTERVAL_MS : IDLE_POLL_INTERVAL_MS,
        )
      : undefined;
    if (resumed) poll();

    return () => {
      cancelled = true;
      window.clearInterval(intervalId);
    };
  }, [
    definitionId,
    triggersEnabled,
    latestRunId,
    runInFlight,
    onRuns,
    surfaceActive,
  ]);
}
