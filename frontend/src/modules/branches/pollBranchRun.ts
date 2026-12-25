import { branchApi, type ProjectBranchRun } from "./api";

export const RUNNING = new Set(["queued", "running", "stalled"]);

/** Schedule only after a response; stopping also aborts the in-flight request. */
export function pollBranchRun(
  runId: string,
  onUpdate: (run: ProjectBranchRun) => void,
  onError: (error: unknown) => void,
) {
  const controller = new AbortController();
  let timer: ReturnType<typeof setTimeout>;
  const poll = async () => {
    try {
      const next = await branchApi.run(runId, controller.signal);
      if (controller.signal.aborted) return;
      onUpdate(next);
      if (RUNNING.has(next.status)) timer = setTimeout(() => void poll(), 1000);
    } catch (error) {
      if (!controller.signal.aborted) onError(error);
    }
  };
  timer = setTimeout(() => void poll(), 1000);
  return () => {
    controller.abort();
    clearTimeout(timer);
  };
}
