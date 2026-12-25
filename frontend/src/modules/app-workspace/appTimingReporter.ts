import type { AppTimingAggregator, AppTimingReport } from "./appTimingAggregator";

/**
 * Sends an app's timing aggregates to the server on a timer, and once more
 * when the page is hidden or the session ends.
 *
 * Diagnostics are posted once per run, a quarter second after the app mounts,
 * which is before any visitor has done anything. Timings accumulate for as
 * long as the app is used, so they have their own cadence. Reports are
 * disjoint slices (`drain` resets), so a failed send drops that slice and
 * nothing is ever sent twice.
 */
export const TIMING_REPORT_INTERVAL_MS = 60_000;

export interface AppTimingReporterOptions {
  aggregator: AppTimingAggregator;
  send: (report: AppTimingReport) => Promise<unknown>;
  intervalMs?: number;
  target?: Pick<Window, "addEventListener" | "removeEventListener"> & {
    document?: Pick<Document, "visibilityState">;
  };
  onError?: (error: unknown) => void;
}

/** Start reporting; the returned function stops it after a final flush. */
export function startAppTimingReporter({
  aggregator,
  send,
  intervalMs = TIMING_REPORT_INTERVAL_MS,
  target = window,
  onError = () => {},
}: AppTimingReporterOptions): () => void {
  const flush = () => {
    const report = aggregator.drain();
    if (!report) return;
    void send(report).catch(onError);
  };
  const timer = setInterval(flush, intervalMs);
  const onHide = () => {
    if (target.document?.visibilityState === "hidden") flush();
  };
  target.addEventListener("pagehide", flush);
  target.addEventListener("visibilitychange", onHide);
  return () => {
    clearInterval(timer);
    target.removeEventListener("pagehide", flush);
    target.removeEventListener("visibilitychange", onHide);
    flush();
  };
}
