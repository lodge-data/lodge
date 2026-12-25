import { defineSourceText } from "@/lib/i18n";
import { TABULAR_RUN_TERMINAL, type TabularOntologyRun } from "./api";
import { stageLabel } from "./materializationProgress";

/** Observed work can repeat within a batch; stage order never proves completion. */
export function materializationPhases(run: TabularOntologyRun) {
  if (run.status === "queued") return [];
  const terminal = TABULAR_RUN_TERMINAL.includes(run.status);
  const current = terminal
    ? run.phase_progress?.stage
    : (run.stage ?? run.phase_progress?.stage);
  const observed = [
    ...(current ? [current] : []),
    ...Object.keys(run.phase_progress?.attempt_steps_seconds ?? {}).filter(
      (stage) => stage !== current,
    ),
  ];
  return observed.map((stage) => ({
    stage,
    label: stageLabel({
      ...run,
      stage,
      status: "running",
      property_index: null,
    }),
    status:
      stage !== current
        ? defineSourceText("Observed")
        : run.status === "failed"
          ? defineSourceText("Failed")
          : run.status === "cancelled"
            ? defineSourceText("Cancelled")
            : terminal
              ? defineSourceText("Finished")
              : run.status === "stalled"
                ? defineSourceText("Stalled")
                : defineSourceText("Current"),
  }));
}
