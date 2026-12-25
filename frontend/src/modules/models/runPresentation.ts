import { defineText, type LocalizedText } from "@/lib/i18n";

import type { ModelRun } from "./api";
import { progressPercent } from "./format";

/** Plain-language status of a run's current step, for the runs table. */
export function runStepText(run: ModelRun): LocalizedText {
  const progress = run.progress ?? {};
  const runner =
    typeof progress.runner_name === "string" ? progress.runner_name : null;
  const message = typeof progress.message === "string" ? progress.message : null;
  if (run.provider !== "self_hosted") return run.phase;
  switch (run.phase) {
    case "admitted":
    case "staging_inputs":
    case "submission_interrupted":
      return defineText("Preparing the video and tables");
    case "awaiting_runner":
      return defineText("Waiting for a GPU runner");
    case "runner_claimed":
      return runner
        ? defineText("Starting on {value0}", { value0: runner })
        : defineText("Starting on a runner");
    case "runner_running":
      return runner
        ? defineText("Running on {value0}", { value0: runner })
        : defineText("Running on a runner");
    case "runner_completed":
      return run.status === "succeeded"
        ? defineText("Results are ready")
        : defineText("Writing results");
    case "cancellation_requested":
      return defineText("Stopping the runner");
    default:
      return message ?? run.phase;
  }
}

/** The runner's own progress line while it is running the model. */
export function runDetailText(run: ModelRun): string | null {
  if (run.provider !== "self_hosted" || run.phase !== "runner_running") return null;
  const message = run.progress?.message;
  return typeof message === "string" && message ? message : null;
}

/** Percent complete; self-hosted runners always report 0 to 100. */
export function runPercent(run: ModelRun): number | null {
  if (run.provider !== "self_hosted") return progressPercent(run.progress ?? {});
  const value = run.progress?.percent;
  if (typeof value !== "number" || !Number.isFinite(value)) return null;
  return Math.max(0, Math.min(100, value));
}
