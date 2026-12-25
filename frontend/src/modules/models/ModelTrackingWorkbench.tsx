import { useMemo, useState } from "react";

import { useI18n } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { Input } from "@/components/ui/input";
import type { ModelAsset, ModelRun, ModelVersion } from "./api";
import { MetricChart } from "./MetricChart";
import { RunComparisonTable } from "./RunComparisonTable";
import { ModelApprovalRequirements } from "./RunConfiguration";
import { MAX_COMPARED_RUNS } from "./trackingApi";
import {
  linesFor,
  defaultComparedRuns,
  metricNames,
  RUN_COLORS,
  runLabel,
} from "./trackingPresentation";
import { useModelDatasets, useRunTracking } from "./useRunTracking";

interface Props {
  projectId: string;
  model: ModelAsset;
  runs: ModelRun[];
  versions: ModelVersion[];
}

/** Metric charts over steps and run-to-run comparison, with each run's output tables. */
export function ModelTrackingWorkbench({ projectId, model, runs, versions }: Props) {
  const { t: i18nT } = useI18n();
  const [picked, setPicked] = useState<string[] | null>(null);
  const [metricFilter, setMetricFilter] = useState("");
  // Until the person chooses, compare recent runs of the same kind.
  const selected = useMemo(() => {
    const known = new Set(runs.map((run) => run.id));
    const chosen = picked === null ? defaultComparedRuns(runs) : picked;
    return chosen.filter((id) => known.has(id)).slice(0, MAX_COMPARED_RUNS);
  }, [picked, runs]);
  const { tracked, error, loading } = useRunTracking(model.id, runs, selected);
  const { datasets } = useModelDatasets(model.id, runs);
  // A run's color follows its place in the run list, never in the selection.
  const colors = useMemo(
    () => new Map(runs.map((run, index) => [run.id, RUN_COLORS[index % RUN_COLORS.length]])),
    [runs],
  );
  const colorOf = (runId: string) => colors.get(runId) ?? RUN_COLORS[0];
  const names = metricNames(tracked);
  const hasFinalMetrics = tracked.some((entry) => Object.values(entry.summary_metrics)
    .some((value) => typeof value === "number"));

  function toggle(runId: string) {
    const next = selected.includes(runId)
      ? selected.filter((id) => id !== runId)
      : [...selected, runId];
    setPicked(next);
  }

  if (runs.length === 0) {
    return (
      <div className="p-3 text-xs text-muted-foreground" data-testid="tracking-empty">
        {i18nT("Metrics appear here once a run is started.")}
      </div>
    );
  }

  return (
    <div className="flex h-full min-h-0" data-testid="model-tracking">
      <aside className="w-52 shrink-0 overflow-auto border-r" aria-label={i18nT("Runs to compare")}>
        <ul>
          {runs.map((run) => {
            const on = selected.includes(run.id);
            const disabled = !on && selected.length >= MAX_COMPARED_RUNS;
            return (
              <li key={run.id} className="border-b">
                <label
                  className={cn(
                    "flex cursor-pointer items-start gap-2 px-2 py-1.5 text-xs hover:bg-surface-hover",
                    disabled && "cursor-not-allowed opacity-50",
                  )}
                >
                  <input
                    type="checkbox"
                    className="mt-0.5"
                    checked={on}
                    disabled={disabled}
                    onChange={() => toggle(run.id)}
                  />
                  <span className="min-w-0 flex-1">
                    <span className="flex items-center gap-1.5">
                      <span
                        className="inline-block h-2 w-2 shrink-0"
                        style={{ background: colorOf(run.id) }}
                      />
                      <span className="truncate font-medium capitalize">{runLabel(run)}</span>
                    </span>
                    <span className="block truncate text-caption capitalize text-muted-foreground">
                      {run.status} · {new Date(run.created_at).toLocaleString()}
                    </span>
                  </span>
                </label>
              </li>
            );
          })}
        </ul>
      </aside>
      <div className="min-w-0 flex-1 overflow-auto p-3">
        {error ? <p className="mb-2 text-xs text-destructive">{error}</p> : null}
        {selected.length === 0 ? (
          <p className="text-xs text-muted-foreground">{i18nT("Choose runs to compare.")}</p>
        ) : loading && tracked.length === 0 ? (
          <div className="h-40 animate-pulse bg-muted/40" data-testid="tracking-loading" />
        ) : (
          <>
            <Input className="mb-2 h-7 max-w-xs text-xs" aria-label={i18nT("Filter metrics")}
              placeholder={i18nT("Filter metrics")}
              value={metricFilter} onChange={(event) => setMetricFilter(event.target.value)} />
            <ModelApprovalRequirements policy={model.release_policy} />
            {names.length === 0 && !hasFinalMetrics ? (
              <p className="mb-3 border-y py-3 text-xs text-muted-foreground" data-testid="no-metrics">
                {i18nT("The selected runs have not reported metrics.")}
              </p>
            ) : names.length > 0 ? (
              <div className="mb-3 grid gap-3 [grid-template-columns:repeat(auto-fill,minmax(18rem,1fr))]">
                {names.filter((name) => name.toLowerCase().includes(metricFilter.trim().toLowerCase())).map((name) => (
                  <MetricChart key={name} name={name} lines={linesFor(name, tracked, colorOf)} />
                ))}
              </div>
            ) : null}
            <RunComparisonTable
              projectId={projectId}
              tracked={tracked}
              outputs={datasets?.outputs ?? []}
              colorOf={colorOf}
              versions={versions}
              metricFilter={metricFilter}
            />
          </>
        )}
      </div>
    </div>
  );
}
