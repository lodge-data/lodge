import { renderToStaticMarkup } from "react-dom/server";
import { expect, it } from "vitest";
import type { ProjectTabularOntologyRun } from "@/modules/tabular-ontology/api";
import { MaterializationRetryHistory } from "./MaterializationRetryHistory";

it.each(["statement_timeout_retry", "lock_contention_retry"])(
  "keeps exact previous %s error and timings separate from current attempt",
  (retryKey) => {
    const error = "timeout <script>\n" + "complete statement ".repeat(500);
    const run = {
      execution_options: {
        stage_timings: { seconds: { current: 999 } },
        [retryKey]: {
          attempt: 1,
          error,
          phase_progress: { attempt_steps_seconds: { old_phase: 600 } },
          stage_timings: {
            seconds: { old_query: 599 },
            db_calls: { old_query: 2 },
          },
        },
      },
    } as unknown as ProjectTabularOntologyRun;
    const html = renderToStaticMarkup(
      <MaterializationRetryHistory run={run} />,
    );
    expect(html).toContain(
      "Call counts cover execute operations; streamed fetches contribute time only.",
    );
    expect(html).toContain("Previous attempt");
    expect(html).toContain(
      retryKey === "lock_contention_retry"
        ? "Another database writer was busy; retry scheduled."
        : "Stopped after a database timeout; retry scheduled.",
    );
    expect(html).toContain("600.000s");
    expect(html).toContain("599.000s");
    expect(html).toContain("Database calls");
    expect(html).toContain("—");
    expect(html).not.toContain("999");
    expect(html).not.toContain("<script>");
    expect(html.match(/complete statement /g)).toHaveLength(500);
    delete (run.execution_options[retryKey] as { stage_timings?: unknown })
      .stage_timings;
    expect(
      renderToStaticMarkup(<MaterializationRetryHistory run={run} />),
    ).not.toContain("old_query");
  },
);
