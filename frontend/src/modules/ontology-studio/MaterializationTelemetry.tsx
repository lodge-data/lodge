import { defineSourceText } from "@/lib/i18n";
import { formatNumber } from "@/lib/format";
import type { ProjectTabularOntologyRun } from "@/modules/tabular-ontology/api";
import { materializationPhases } from "@/modules/tabular-ontology/materializationPhases";
import { PropertyIndexProgress } from "./PropertyIndexProgress";
import { MaterializationRetryHistory } from "./MaterializationRetryHistory";
import { FieldRow, InspectorSection } from "./ui";

function duration(seconds: number | null | undefined): string {
  if (seconds == null || !Number.isFinite(seconds)) return "—";
  const value = Math.max(0, Math.floor(seconds));
  if (value < 60) return `${value}s`;
  return `${Math.floor(value / 60)}m ${value % 60}s`;
}

/** Measurements are independent: a heartbeat does not mean work advanced. */
export function MaterializationTelemetry({
  run,
}: {
  run: ProjectTabularOntologyRun;
}) {
  const timings = run.execution_options.stage_timings as
    | {
        seconds?: Record<string, number>;
        db_seconds?: Record<string, number>;
        db_calls?: Record<string, number>;
        thread_cpu_seconds?: Record<string, number>;
        items?: Record<string, number>;
        source?: Record<string, number>;
        at?: string;
      }
    | undefined;
  const activity = run.completed_at ? (run.property_index ?? run) : run;
  const phaseStart = activity.active_stage_started_at
    ? Date.parse(activity.active_stage_started_at)
    : NaN;
  const end = activity.completed_at
    ? Date.parse(activity.completed_at)
    : Date.now();
  const measurements = Object.keys(timings?.seconds ?? {}).sort(
    (a, b) => (timings?.seconds?.[b] ?? 0) - (timings?.seconds?.[a] ?? 0),
  );
  const seconds = (value: number | undefined) =>
    value !== undefined && Number.isFinite(value)
      ? `${value.toFixed(3)}s`
      : "—";
  const count = (value: number | undefined) =>
    value !== undefined && Number.isFinite(value) ? formatNumber(value) : "—";
  return (
    <InspectorSection label={defineSourceText("Activity")}>
      <FieldRow label={defineSourceText("Time in this step")}>
        {duration((end - phaseStart) / 1000)}
      </FieldRow>
      <FieldRow label={defineSourceText("Since work advanced")}>
        {duration(activity.health?.seconds_since_progress)}
      </FieldRow>
      <FieldRow label={defineSourceText("Since worker heartbeat")}>
        {duration(activity.health?.seconds_since_heartbeat)}
      </FieldRow>
      {timings?.source?.cleanup_evidence_deleted !== undefined && (
        <FieldRow label={defineSourceText("Outdated evidence removed")}>
          {formatNumber(timings.source.cleanup_evidence_deleted)}
        </FieldRow>
      )}
      {timings?.source?.cleanup_relationships_deleted !== undefined && (
        <FieldRow label={defineSourceText("Outdated relationships removed")}>
          {formatNumber(timings.source.cleanup_relationships_deleted)}
        </FieldRow>
      )}
      <div className="mt-2 max-h-40 overflow-auto">
        {materializationPhases(run).map(({ stage, label, status }) => (
          <FieldRow key={stage} label={label}>
            {status}
          </FieldRow>
        ))}
      </div>
      {measurements.length > 0 && (
        <details className="mt-2 min-w-0 text-xs">
          <summary className="cursor-pointer text-muted-foreground">
            {defineSourceText("Developer timing details")}
          </summary>
          <p className="my-2 text-muted-foreground">
            {defineSourceText(
              "Measurements overlap; do not add durations. Database time excludes unmeasured cursor setup; CPU covers the current thread. Call counts cover execute operations; streamed fetches contribute time only.",
            )}
          </p>
          {Object.keys(run.phase_progress?.attempt_steps_seconds ?? {}).length >
            0 && (
            <div className="mb-2 max-h-40 overflow-auto">
              <p className="font-medium">
                {defineSourceText("Time by step in this attempt")}
              </p>
              {Object.entries(
                run.phase_progress?.attempt_steps_seconds ?? {},
              ).map(([step, seconds]) => (
                <div
                  key={step}
                  className="flex justify-between gap-2 border-t border-border/40 py-1"
                >
                  <span className="min-w-0 break-words">{step}</span>
                  <span className="whitespace-nowrap tabular-nums">
                    {Number.isFinite(seconds) ? seconds.toFixed(3) : "—"}s
                  </span>
                </div>
              ))}
            </div>
          )}
          <div className="max-h-64 overflow-auto">
            <table className="w-full min-w-[36rem] text-xs">
              <thead>
                <tr>
                  <th className="text-left font-medium">
                    {defineSourceText("Operation")}
                  </th>
                  <th className="text-right font-medium">
                    {defineSourceText("Elapsed")}
                  </th>
                  {[
                    defineSourceText("Database"),
                    defineSourceText("Database calls"),
                    defineSourceText("Thread CPU"),
                    defineSourceText("Items"),
                  ].map((label) => (
                    <th
                      key={label}
                      scope="col"
                      className="text-right font-medium"
                    >
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {measurements.map((name) => (
                  <tr key={name} className="border-t border-border/40">
                    <td className="max-w-64 break-words py-1 pr-2">{name}</td>
                    <td className="whitespace-nowrap text-right tabular-nums">
                      {seconds(timings?.seconds?.[name])}
                    </td>
                    <td className="whitespace-nowrap text-right tabular-nums">
                      {seconds(timings?.db_seconds?.[name])}
                    </td>
                    <td className="text-right tabular-nums">
                      {count(timings?.db_calls?.[name])}
                    </td>
                    <td className="whitespace-nowrap text-right tabular-nums">
                      {seconds(timings?.thread_cpu_seconds?.[name])}
                    </td>
                    <td className="text-right tabular-nums">
                      {count(timings?.items?.[name])}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </details>
      )}
      <PropertyIndexProgress run={run.property_index} />
      <MaterializationRetryHistory run={run} />
    </InspectorSection>
  );
}
