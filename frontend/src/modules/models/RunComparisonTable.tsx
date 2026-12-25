import { Link } from "react-router-dom";

import { useI18n } from "@/lib/i18n";
import type { ModelVersion } from "./api";
import { formatMicroUsd } from "./format";
import { RunConfiguration } from "./RunConfiguration";
import type { ModelOutput, RunTracking } from "./trackingApi";
import {
  differingParameters,
  finalValue,
  formatMetricValue,
  metricNames,
  parameterText,
  runLabel,
  runSeconds,
} from "./trackingPresentation";

interface Props {
  projectId: string;
  tracked: RunTracking[];
  outputs: ModelOutput[];
  colorOf: (runId: string) => string;
  versions?: ModelVersion[];
  metricFilter?: string;
}

function duration(seconds: number | null): string {
  if (seconds === null) return "—";
  if (seconds < 60) return `${seconds}s`;
  const minutes = Math.floor(seconds / 60);
  return minutes < 60 ? `${minutes}m ${seconds % 60}s` : `${Math.floor(minutes / 60)}h ${minutes % 60}m`;
}

/** Runs as columns, so each row reads across runs: state, cost, parameters, final metrics, outputs. */
export function RunComparisonTable({ projectId, tracked, outputs, colorOf, versions = [], metricFilter = "" }: Props) {
  const { t: i18nT } = useI18n();
  const parameters = differingParameters(tracked);
  const matches = (name: string) => name.toLowerCase().includes(metricFilter.trim().toLowerCase());
  const metrics = metricNames(tracked).filter(matches);
  const summaryNames = [
    ...new Set(
      tracked.flatMap((entry) =>
        Object.entries(entry.summary_metrics)
          .filter(([, value]) => typeof value === "number")
          .map(([name]) => name),
      ),
    ),
  ].sort().filter(matches);
  const row = (label: string, cell: (entry: RunTracking) => React.ReactNode, key = label) => (
    <tr key={key} className="border-b">
      <th className="w-32 px-2 py-1 text-left font-normal text-muted-foreground">
        {label}
      </th>
      {tracked.map((entry) => (
        <td key={entry.run.id} className="px-2 py-1 align-top">
          {cell(entry)}
        </td>
      ))}
    </tr>
  );
  return (
    <div className="overflow-x-auto border" data-testid="run-comparison">
      <table className="w-full min-w-[28rem] text-xs">
        <thead>
          <tr className="border-b bg-muted/20">
            <th className="w-32 px-2 py-1.5" />
            {tracked.map((entry) => (
              <th key={entry.run.id} className="px-2 py-1.5 text-left font-medium">
                <span className="inline-flex items-center gap-1.5">
                  <span
                    className="inline-block h-2 w-2 shrink-0"
                    style={{ background: colorOf(entry.run.id) }}
                  />
                  <span className="capitalize">{runLabel(entry.run)}</span>
                </span>
              </th>
            ))}
          </tr>
        </thead>
        <tbody>
          {row(i18nT("Run setup"), (entry) => (
            <RunConfiguration projectId={projectId} run={entry.run} versions={versions} />
          ))}
          {row(i18nT("State"), (entry) => <span className="capitalize">{entry.run.status}</span>)}
          {row(i18nT("Duration"), (entry) => duration(runSeconds(entry.run)))}
          {row(i18nT("Cost"), (entry) =>
            formatMicroUsd(
              entry.run.actual_cost_microusd ?? entry.run.accrued_cost_microusd,
              entry.run.cost_currency,
            ),
          )}
          {parameters.map((name) =>
            row(name, (entry) => parameterText(entry.parameters[name]), `param-${name}`),
          )}
          {metrics.map((name) =>
            row(
              i18nT("{value0} (last step)", { value0: name }),
              (entry) => {
                const value = finalValue(entry.series.find((item) => item.name === name));
                return value === null ? i18nT("Not logged") : <span className="font-mono">{formatMetricValue(value)}</span>;
              },
              `metric-${name}`,
            ),
          )}
          {summaryNames.map((name) =>
            row(
              name,
              (entry) => {
                const value = entry.summary_metrics[name];
                return typeof value === "number" ? (
                  <span className="font-mono">{formatMetricValue(value)}</span>
                ) : (
                  i18nT("Not logged")
                );
              },
              `summary-${name}`,
            ),
          )}
          {row(i18nT("Output table"), (entry) => {
            const output = outputs.find((item) => item.run_id === entry.run.id);
            return output ? (
              <Link
                className="font-medium hover:underline"
                to={`/projects/${projectId}/tables/${output.table_id}`}
              >
                {output.display_name}
                <span className="ml-1 text-muted-foreground">({output.row_count})</span>
              </Link>
            ) : (
              "—"
            );
          })}
        </tbody>
      </table>
    </div>
  );
}
