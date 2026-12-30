import { useCallback, useEffect, useRef } from "react";
import { ApiRequestError } from "@/api/response";
import { useLatest } from "@/hooks/useLatest";
import type { WorkspaceCommandResult } from "@/modules/research-agent/workspaceCommandTypes";
import { claimAppPreviewRequest } from "./api";
import type { AppPreviewStep } from "./appPreviewProtocol";

/** How often a visible, editable app asks whether the agent queued a run. */
export const PREVIEW_RUN_POLL_MS = 3_000;

interface InFlightRun {
  key: string;
  promise: Promise<WorkspaceCommandResult>;
}

interface AppPreviewRunRequestsOptions {
  workspaceId: string | null;
  enabled: boolean;
  run: RunAppPreview;
}

export type RunAppPreview = (
  revision: number,
  steps?: AppPreviewStep[],
) => Promise<WorkspaceCommandResult>;

/**
 * Run the preview revisions the agent asks for, whatever delivered the ask.
 *
 * The agent's run_preview used to reach this app only through a chat block
 * rendering live, so runs from background continuations or history never ran
 * and the agent looped on stale diagnostics. The mounted workspace now claims
 * queued runs itself while the page is visible. The returned function runs a
 * live chat command; it consumes the queued request and shares one in-flight
 * run with the poller, so a revision arriving both ways builds once.
 */
export function useAppPreviewRunRequests({
  workspaceId,
  enabled,
  run,
}: AppPreviewRunRequestsOptions): RunAppPreview {
  const inFlightRef = useRef<InFlightRun | null>(null);

  const runRequested = useCallback(
    (revision: number, steps: AppPreviewStep[] = []) => {
      const inFlight = inFlightRef.current;
      const key = JSON.stringify([revision, steps]);
      if (inFlight && inFlight.key === key) return inFlight.promise;
      const promise = run(revision, steps).finally(() => {
        if (inFlightRef.current?.promise === promise) inFlightRef.current = null;
      });
      inFlightRef.current = { key, promise };
      return promise;
    },
    [run],
  );
  const runRequestedRef = useLatest(runRequested);

  // A live chat command consumes the queued request too, so the next poll
  // does not rebuild a revision this command already ran. If the queue holds
  // a newer ask than the command, the newer one is what the agent wants.
  const runCommanded = useCallback(
    async (revision: number, steps: AppPreviewStep[] = []) => {
      if (enabled && workspaceId) {
        const claimed = await claimAppPreviewRequest(workspaceId).then(
          ({ request }) => request,
          () => null,
        );
        if (claimed && claimed.revision > revision) {
          return runRequested(claimed.revision, claimed.steps);
        }
      }
      return runRequested(revision, steps);
    },
    [enabled, runRequested, workspaceId],
  );

  useEffect(() => {
    if (!enabled || !workspaceId) return;
    const id = workspaceId;
    let stopped = false;
    let claiming = false;
    const stop = () => {
      stopped = true;
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", tick);
    };
    async function tick() {
      if (stopped || claiming || document.visibilityState !== "visible") return;
      claiming = true;
      try {
        const { request } = await claimAppPreviewRequest(id);
        if (!stopped && request) {
          await runRequestedRef.current(request.revision, request.steps);
        }
      } catch (error) {
        // Losing access is permanent for this mount; anything else is retried
        // on the next tick.
        if (
          error instanceof ApiRequestError &&
          (error.status === 403 || error.status === 404)
        ) {
          stop();
        }
      } finally {
        claiming = false;
      }
    }
    const timer = window.setInterval(() => void tick(), PREVIEW_RUN_POLL_MS);
    document.addEventListener("visibilitychange", tick);
    void tick();
    return stop;
  }, [enabled, runRequestedRef, workspaceId]);

  return runCommanded;
}
