import { useCallback, useEffect, useRef, useState } from "react";

import { getPendingApprovalCount } from "@/modules/approvals/api";
import { APPROVALS_REFRESH_EVENT } from "@/modules/approvals/events";

/** How often the badge re-polls the live pending-approval count. Matches the
 * notification bell's cadence so the two awareness surfaces stay in step. */
const POLL_MS = 30_000;

/** Live count of pending-approval operation runs for ``projectId``, for the
 * Approvals-tab badge.
 *
 * Polls every {@link POLL_MS} and also re-fetches immediately when an
 * approve/cancel action dispatches ``APPROVALS_REFRESH_EVENT`` on the window,
 * so acting on the queue updates the badge without waiting out the poll.
 * Returns 0 (and skips fetching) when no project is active. Mirrors the
 * abort/latest-wins discipline of the notification bell's count poller. */
export function usePendingApprovalCount(projectId: string | undefined): number {
  const [count, setCount] = useState(0);
  const abortRef = useRef<AbortController | null>(null);

  const refresh = useCallback(async () => {
    if (!projectId) {
      setCount(0);
      return;
    }
    abortRef.current?.abort();
    const controller = new AbortController();
    abortRef.current = controller;
    try {
      const next = await getPendingApprovalCount(projectId, {
        signal: controller.signal,
      });
      // Only commit the latest in-flight request's result.
      if (abortRef.current !== controller) return;
      setCount(next);
    } catch (e) {
      if ((e as Error)?.name === "AbortError") return;
      // Transient failure: keep the last known count rather than flashing 0.
    }
  }, [projectId]);

  // Initial load + reload whenever the active project changes. Deferred via
  // queueMicrotask (with an active guard) so the first fetch's setState does
  // not run synchronously inside the effect body - mirrors the notification
  // center's mount pattern.
  useEffect(() => {
    let active = true;
    queueMicrotask(() => {
      if (active) void refresh();
    });
    return () => {
      active = false;
      abortRef.current?.abort();
    };
  }, [refresh]);

  useEffect(() => {
    const id = window.setInterval(() => void refresh(), POLL_MS);
    return () => window.clearInterval(id);
  }, [refresh]);

  useEffect(() => {
    const onRefresh = () => void refresh();
    window.addEventListener(APPROVALS_REFRESH_EVENT, onRefresh);
    return () => window.removeEventListener(APPROVALS_REFRESH_EVENT, onRefresh);
  }, [refresh]);

  return count;
}
