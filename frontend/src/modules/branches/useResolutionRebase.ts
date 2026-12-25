import { useEffect, useRef, useState } from "react";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { branchApi, type BranchResolutionRun } from "./api";

/** Resolution run statuses that have not settled yet. */
export const REBASE_ACTIVE = new Set(["queued", "running", "cancelling"]);

const errorMessage = (error: unknown) =>
  error instanceof Error ? error.message : "Rebase failed";

/**
 * Queues and follows a branch resolution rebase.
 *
 * The rebase is a resolution run, not a branch run, so it is polled here and
 * ``onSettled`` fires once when it ends, so the review reads its checks again.
 */
export function useResolutionRebase(branchId: string, onSettled: () => void) {
  const [rebase, setRebase] = useState<
    BranchResolutionRun & { branchId: string }
  >();
  const [startError, setStartError] = useState<string>();
  const [starting, setStarting] = useState(false);
  const settled = useRef(onSettled);
  useEffect(() => {
    settled.current = onSettled;
  }, [onSettled]);
  const current = rebase?.branchId === branchId ? rebase : undefined;
  const activeId =
    current && REBASE_ACTIVE.has(current.status) ? current.id : null;
  const poll = usePolledFetch(
    activeId,
    (signal) => branchApi.resolutionRun(activeId ?? "", signal),
    2000,
  );
  useEffect(() => {
    const next = poll.data;
    if (!next || next.id !== activeId) return;
    setRebase({ ...next, branchId });
    if (!REBASE_ACTIVE.has(next.status)) settled.current();
  }, [poll.data, activeId, branchId]);

  const start = async () => {
    if (starting || activeId) return;
    setStarting(true);
    setStartError(undefined);
    try {
      const queued = await branchApi.rebaseResolution(branchId);
      setRebase({
        id: queued.run_id,
        status: queued.status,
        error_text: null,
        branchId,
      });
    } catch (error) {
      setStartError(errorMessage(error));
    } finally {
      setStarting(false);
    }
  };

  return {
    rebase: current,
    error: startError ?? (activeId ? (poll.error ?? undefined) : undefined),
    busy: starting || Boolean(activeId),
    start,
  };
}
