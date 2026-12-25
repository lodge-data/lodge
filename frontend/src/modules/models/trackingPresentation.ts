import type { ModelRun } from "./api";
import type { MetricSeries, MetricSeriesPoint, RunTracking } from "./trackingApi";

/** Categorical chart colors in fixed slot order (validated light and dark). */
export const RUN_COLORS = [
  "var(--chart-1, #2a78d6)",
  "var(--chart-2, #eb6834)",
  "var(--chart-3, #1baf7a)",
  "var(--chart-4, #eda100)",
  "var(--chart-5, #e87ba4)",
  "var(--chart-6, #008300)",
  "var(--chart-7, #6250d6)",
  "var(--chart-8, #e34948)",
];

export interface ChartLine {
  runId: string;
  label: string;
  color: string;
  points: MetricSeriesPoint[];
}

/** Every metric name any of the runs logged, sorted. */
export function metricNames(tracked: RunTracking[]): string[] {
  const names = new Set<string>();
  tracked.forEach((entry) => entry.series.forEach((series) => names.add(series.name)));
  return [...names].sort((a, b) => a.localeCompare(b));
}

/** One line per run that logged `name`. A run keeps its color whichever runs are shown. */
export function linesFor(
  name: string,
  tracked: RunTracking[],
  colorOf: (runId: string) => string,
): ChartLine[] {
  return tracked.flatMap((entry) => {
    const series = entry.series.find((item) => item.name === name);
    if (!series || series.points.length === 0) return [];
    return [
      {
        runId: entry.run.id,
        label: runLabel(entry.run),
        color: colorOf(entry.run.id),
        points: series.points,
      },
    ];
  });
}

export function runLabel(run: Pick<ModelRun, "id" | "run_kind">): string {
  return `${run.run_kind.replace("_", " ")} ${run.id.slice(0, 8)}`;
}

/** Start with comparable work: evaluations alongside evaluations, rather than training. */
export function defaultComparedRuns(runs: ModelRun[]): string[] {
  return runs.filter((run) => run.run_kind === runs[0]?.run_kind).slice(0, 3).map((run) => run.id);
}

/** The value at a series' highest step. */
export function finalValue(series: MetricSeries | undefined): number | null {
  if (!series || series.points.length === 0) return null;
  return series.points[series.points.length - 1].value;
}

export function formatMetricValue(value: number): string {
  if (value === 0) return "0";
  const magnitude = Math.abs(value);
  if (magnitude >= 1000) return value.toFixed(0);
  if (magnitude >= 1) return value.toFixed(3).replace(/\.?0+$/, "");
  return value.toPrecision(3).replace(/\.?0+$/, "");
}

/** Parameter names whose values differ between the runs, so a comparison shows only what changed. */
export function differingParameters(tracked: RunTracking[]): string[] {
  const names = new Set<string>();
  tracked.forEach((entry) => Object.keys(entry.parameters).forEach((key) => names.add(key)));
  return [...names]
    .filter((name) => {
      const values = new Set(tracked.map((entry) => JSON.stringify(entry.parameters[name] ?? null)));
      return values.size > 1;
    })
    .sort((a, b) => a.localeCompare(b));
}

export function parameterText(value: unknown): string {
  if (value === undefined || value === null) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return Array.isArray(value) ? value.map(parameterText).join(", ") : Object.entries(value)
    .map(([key, item]) => `${key}: ${parameterText(item)}`)
    .join(", ");
}

/** Whole seconds a run has been or was executing; null before it starts. */
export function runSeconds(run: ModelRun, now: number = Date.now()): number | null {
  if (!run.started_at) return null;
  const end = run.completed_at ? Date.parse(run.completed_at) : now;
  return Math.max(0, Math.round((end - Date.parse(run.started_at)) / 1000));
}

/** Nice axis ticks covering [min, max]. */
export function axisTicks(min: number, max: number, count = 4): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [];
  if (min === max) return [min];
  const rough = (max - min) / count;
  const power = Math.pow(10, Math.floor(Math.log10(rough)));
  const fraction = rough / power;
  const step = (fraction >= 5 ? 5 : fraction >= 2 ? 2 : 1) * power;
  const ticks: number[] = [];
  for (let tick = Math.ceil(min / step) * step; tick <= max + step * 1e-9; tick += step) {
    ticks.push(Number(tick.toPrecision(12)));
  }
  return ticks;
}
