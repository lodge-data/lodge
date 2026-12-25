import { defineSourceText } from "@/lib/i18n";
import type { ProjectTabularOntologyRun } from "@/modules/tabular-ontology/api";

/** The retry snapshot is historical; never substitute current attempt measurements. */
export function MaterializationRetryHistory({
  run,
}: {
  run: ProjectTabularOntologyRun;
}) {
  const retry = (run.execution_options.lock_contention_retry ??
    run.execution_options.statement_timeout_retry) as
    | {
        attempt?: number;
        at?: string;
        error?: string;
        phase_progress?: { attempt_steps_seconds?: Record<string, number> };
        stage_timings?: Record<string, Record<string, number>>;
      }
    | undefined;
  if (!retry) return null;
  const phases = Object.entries(
    retry.phase_progress?.attempt_steps_seconds ?? {},
  );
  const timing = retry.stage_timings ?? {};
  const operations = Object.keys(timing.seconds ?? {});
  const value = (number: number | undefined, seconds = false) =>
    number != null && Number.isFinite(number)
      ? seconds
        ? `${number.toFixed(3)}s`
        : String(number)
      : "—";
  return (
    <details className="mt-2 min-w-0 text-xs">
      <summary className="cursor-pointer text-muted-foreground">
        {defineSourceText("Previous attempt")}
        {retry.attempt != null ? ` ${retry.attempt}` : ""}
      </summary>
      <div className="max-h-80 overflow-auto py-2">
        <p>
          {run.execution_options.lock_contention_retry
            ? defineSourceText(
                "Another database writer was busy; retry scheduled.",
              )
            : defineSourceText(
                "Stopped after a database timeout; retry scheduled.",
              )}
        </p>
        {retry.at && <p className="mt-1 text-muted-foreground">{retry.at}</p>}
        <details className="mt-2">
          <summary className="cursor-pointer">
            {defineSourceText("Previous attempt technical details")}
          </summary>
          {retry.error && (
            <pre className="my-2 max-h-40 overflow-auto whitespace-pre-wrap break-words">
              {retry.error}
            </pre>
          )}
          {phases.length > 0 && (
            <table className="my-2 w-full text-xs">
              <caption className="text-left">
                {defineSourceText("Recorded step durations")}
              </caption>
              <tbody>
                {phases.map(([name, seconds]) => (
                  <tr key={name}>
                    <td className="break-all pr-2">{name}</td>
                    <td className="text-right tabular-nums">
                      {value(seconds, true)}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
          {operations.length > 0 && (
            <>
              <p>
                {defineSourceText(
                  "Measurements overlap; do not add durations. Database time excludes unmeasured cursor setup; CPU covers the current thread. Call counts cover execute operations; streamed fetches contribute time only.",
                )}
              </p>
              <div className="max-h-64 overflow-auto">
                <table className="mt-2 min-w-[36rem] w-full text-xs">
                  <thead>
                    <tr>
                      {[
                        defineSourceText("Operation"),
                        defineSourceText("Elapsed"),
                        defineSourceText("Database"),
                        defineSourceText("Database calls"),
                        defineSourceText("Thread CPU"),
                        defineSourceText("Items"),
                      ].map((label) => (
                        <th key={label} className="text-left" scope="col">
                          {label}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {operations.map((name) => (
                      <tr key={name}>
                        <td className="break-all pr-2">{name}</td>
                        {[
                          "seconds",
                          "db_seconds",
                          "db_calls",
                          "thread_cpu_seconds",
                          "items",
                        ].map((metric) => (
                          <td
                            key={metric}
                            className="whitespace-nowrap tabular-nums"
                          >
                            {value(
                              timing[metric]?.[name],
                              metric.endsWith("seconds"),
                            )}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            </>
          )}
        </details>
      </div>
    </details>
  );
}
