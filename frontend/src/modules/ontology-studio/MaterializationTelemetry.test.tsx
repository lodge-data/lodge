import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import type { ProjectTabularOntologyRun } from "@/modules/tabular-ontology/api";
import { MaterializationTelemetry } from "./MaterializationTelemetry";

describe("materialization telemetry", () => {
  it("uses search-worker activity after the parent completes", () => {
    const run = {
      status: "completed",
      completed_at: "2026-09-08T08:00:00Z",
      health: { seconds_since_progress: 999, seconds_since_heartbeat: 999 },
      execution_options: {},
      property_index: {
        status: "completed",
        active_stage_started_at: "2026-09-08T08:10:00Z",
        completed_at: "2026-09-08T08:10:08Z",
        health: { seconds_since_progress: 3, seconds_since_heartbeat: 2 },
      },
    } as unknown as ProjectTabularOntologyRun;
    const html = renderToStaticMarkup(<MaterializationTelemetry run={run} />);
    expect(html).toContain("Search update");
    expect(html).toContain("Value changes committed");
    expect(html).toContain(">8s<");
    expect(html).toContain(">3s<");
    expect(html).toContain(">2s<");
    expect(html).not.toContain("16m 39s");
  });
  it("shows database, query, CPU and item measurements without inventing missing values", () => {
    const run = {
      status: "running",
      stage: "cleaning_relationship_evidence",
      health: { seconds_since_progress: 15, seconds_since_heartbeat: 2 },
      execution_options: {
        stage_timings: {
          seconds: { cleanup: 7.25, other: 1 },
          db_seconds: { cleanup: 6.125 },
          db_calls: { cleanup: 12 },
          thread_cpu_seconds: { cleanup: 0.125 },
          items: { cleanup: 480 },
        },
      },
    } as unknown as ProjectTabularOntologyRun;
    const html = renderToStaticMarkup(<MaterializationTelemetry run={run} />);
    expect(html).toContain(
      "Call counts cover execute operations; streamed fetches contribute time only.",
    );
    for (const value of [
      "Database",
      "Database calls",
      "Thread CPU",
      "Items",
      "7.250s",
      "6.125s",
      "0.125s",
      "480",
      "12",
      "—",
    ])
      expect(html).toContain(value);
    expect(html).toContain("Measurements overlap; do not add durations");
    expect(html).not.toContain("Pending");
    expect(html).not.toContain(">Done<");
  });
});
