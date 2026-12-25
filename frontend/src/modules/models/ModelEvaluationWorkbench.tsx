import { useState } from "react";
import { ModelEvaluationExamples } from "./ModelEvaluationExamples";
import { Button } from "@/components/ui/button";
import { defineSourceText, getActiveLocale, useI18n } from "@/lib/i18n";
import type { ModelRun, ModelVersion } from "./api";

interface Props {
  projectId: string;
  versions: ModelVersion[];
  runs: ModelRun[];
  onEvaluate: () => void;
  canRun: boolean;
}

function metricNames(versions: ModelVersion[]): string[] {
  const names = new Set<string>();
  versions.forEach((version) => {
    Object.entries(version.metrics_summary).forEach(([name, value]) => {
      if (typeof value === "number" || typeof value === "string")
        names.add(name);
    });
  });
  return [...names].sort();
}

export function ModelEvaluationWorkbench({
  projectId,
  versions,
  runs,
  onEvaluate,
  canRun,
}: Props) {
  const { t: i18nT } = useI18n();
  const evaluations = runs.filter((run) => run.run_kind === "evaluate");
  const [selectedId, setSelectedId] = useState("");
  const selected =
    evaluations.find((run) => run.id === selectedId) ?? evaluations[0];
  const metrics = metricNames(versions);
  return (
    <div className="flex h-full min-h-0 flex-col">
      <div className="flex h-9 shrink-0 items-center justify-between border-b px-2">
        <span className="text-xs text-muted-foreground">
          {i18nT("Predictions and recorded answers")}
        </span>
        <Button
          size="sm"
          onClick={onEvaluate}
          disabled={!canRun || versions.length === 0}
        >
          {i18nT("New evaluation")}
        </Button>
      </div>
      <div className="flex min-h-0 flex-1 flex-col overflow-auto">
        {evaluations.length ? (
          <>
            <div className="flex h-9 shrink-0 items-center border-b px-2">
              <select
                aria-label={i18nT("Evaluation run")}
                value={selected?.id}
                onChange={(event) => setSelectedId(event.target.value)}
                className="min-w-0 max-w-full bg-transparent text-xs"
              >
                {evaluations.map((run) => {
                  const version = versions.find(
                    (item) => item.id === run.source_model_version_id,
                  );
                  return (
                    <option key={run.id} value={run.id}>
                      {version
                        ? `v${version.version}`
                        : i18nT("Version unavailable")}{" "}
                      ·{" "}
                      {new Date(run.created_at).toLocaleString(
                        getActiveLocale(),
                      )}{" "}
                      · {run.status}
                      {run.source_draft_revision != null
                        ? ` · ${i18nT("draft")} ${run.source_draft_revision}`
                        : ""}
                    </option>
                  );
                })}
              </select>
            </div>
            {selected ? (
              <ModelEvaluationExamples
                key={selected.id}
                projectId={projectId}
                run={selected}
              />
            ) : null}
            {selected?.result_summary?.metrics ? (
              <details className="shrink-0 border-t px-2 py-1 text-xs">
                <summary>{i18nT("Evaluation metrics")}</summary>
                <dl className="grid max-h-48 grid-cols-[minmax(0,1fr)_auto] gap-x-4 overflow-auto py-2">
                  {Object.entries(selected.result_summary.metrics).map(
                    ([name, value]) => (
                      <div key={name} className="contents">
                        <dt className="break-words">{name}</dt>
                        <dd>{String(value)}</dd>
                      </div>
                    ),
                  )}
                </dl>
              </details>
            ) : null}
          </>
        ) : (
          <p className="p-3 text-xs text-muted-foreground">
            {i18nT("No independent evaluations have run.")}
          </p>
        )}
        <details className="shrink-0 border-t p-2 text-xs">
          <summary>{i18nT("Version metrics and evaluation history")}</summary>
          <section>
            <h3 className="mb-1 text-xs font-semibold">
              {i18nT("Metric comparison")}
            </h3>
            {versions.length === 0 ? (
              <p className="border-y py-3 text-xs text-muted-foreground">
                {i18nT("Train a model to create the first candidate version.")}
              </p>
            ) : (
              <div className="overflow-x-auto border-y">
                <table className="w-full min-w-[36rem] text-left text-xs">
                  <thead className="bg-muted/20 text-muted-foreground">
                    <tr>
                      <th className="px-2 py-1.5">{i18nT("Version")}</th>
                      <th className="px-2 py-1.5">{i18nT("State")}</th>
                      {metrics.map((name) => (
                        <th key={name} className="px-2 py-1.5">
                          {name}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {versions.map((version) => (
                      <tr key={version.id} className="border-t">
                        <td className="px-2 py-1.5 font-medium">
                          {defineSourceText("v")}
                          {version.version}
                        </td>
                        <td className="px-2 py-1.5 capitalize">
                          {version.state}
                        </td>
                        {metrics.map((name) => (
                          <td key={name} className="px-2 py-1.5 font-mono">
                            {formatMetric(version.metrics_summary[name])}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
          <SliceAnalysis versions={versions} />
          <section className="mt-4">
            <h3 className="mb-1 text-xs font-semibold">
              {i18nT("Independent evaluations")}
            </h3>
            {evaluations.length === 0 ? (
              <p className="border-y py-3 text-xs text-muted-foreground">
                {i18nT("No independent evaluations have run.")}
              </p>
            ) : (
              <table className="w-full table-fixed text-left text-xs">
                <thead className="text-muted-foreground">
                  <tr className="border-b">
                    <th className="w-[18%] px-2 py-1.5">{i18nT("Status")}</th>
                    <th className="w-[26%] px-2 py-1.5">{i18nT("Version")}</th>
                    <th className="w-[30%] px-2 py-1.5">
                      {i18nT("Data snapshot")}
                    </th>
                    <th className="w-[26%] px-2 py-1.5">
                      {i18nT("Completed")}
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {evaluations.map((run) => (
                    <tr key={run.id} className="border-b">
                      <td className="px-2 py-2 capitalize">{run.status}</td>
                      <td className="truncate px-2 py-2 font-mono">
                        {run.source_model_version_id ?? "—"}
                      </td>
                      <td className="truncate px-2 py-2 font-mono">
                        {run.input_bindings[0]?.transaction_id ?? "—"}
                      </td>
                      <td className="px-2 py-2 text-muted-foreground">
                        {run.completed_at
                          ? new Date(run.completed_at).toLocaleString(
                              getActiveLocale(),
                            )
                          : "—"}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            )}
          </section>
        </details>
      </div>
    </div>
  );
}

function SliceAnalysis({ versions }: { versions: ModelVersion[] }) {
  const { t: i18nT } = useI18n();
  const rows = versions.flatMap((version) => {
    const slices = version.metrics_summary.slices;
    if (!slices || typeof slices !== "object" || Array.isArray(slices))
      return [];
    return Object.entries(slices).flatMap(([slice, metrics]) => {
      if (!metrics || typeof metrics !== "object" || Array.isArray(metrics))
        return [];
      return Object.entries(metrics)
        .filter(
          (entry): entry is [string, string | number] =>
            typeof entry[1] === "string" || typeof entry[1] === "number",
        )
        .map(([metric, value]) => ({
          version: version.version,
          slice,
          metric,
          value,
        }));
    });
  });
  if (rows.length === 0) return null;
  return (
    <section className="mt-4">
      <h3 className="mb-1 text-xs font-semibold">{i18nT("Slice analysis")}</h3>
      <div className="max-h-64 overflow-auto border-y">
        <table className="w-full text-left text-xs">
          <thead className="sticky top-0 bg-background text-muted-foreground">
            <tr>
              <th className="px-2 py-1.5">{i18nT("Version")}</th>
              <th className="px-2 py-1.5">{i18nT("Slice")}</th>
              <th className="px-2 py-1.5">{i18nT("Metric")}</th>
              <th className="px-2 py-1.5">{i18nT("Value")}</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((row) => (
              <tr
                key={`${row.version}-${row.slice}-${row.metric}`}
                className="border-t"
              >
                <td className="px-2 py-1.5">
                  {defineSourceText("v")}
                  {row.version}
                </td>
                <td className="px-2 py-1.5">{row.slice}</td>
                <td className="px-2 py-1.5">{row.metric}</td>
                <td className="px-2 py-1.5 font-mono">
                  {formatMetric(row.value)}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function formatMetric(value: unknown): string {
  if (typeof value === "number")
    return Number.isInteger(value) ? String(value) : value.toFixed(4);
  return typeof value === "string" ? value : "—";
}
