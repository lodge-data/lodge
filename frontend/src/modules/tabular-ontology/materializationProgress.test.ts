import { describe, expect, it, vi, beforeEach, afterEach } from "vitest";
import { getActiveLocale, setActiveLocale } from "@/lib/i18n";

import { materializationPhases } from "./materializationPhases";
import { isTabularRunActive, type TabularOntologyRun } from "./api";
import {
  isTerminal,
  progressFraction,
  phaseProgress,
  estimatedStart,
  phaseProgressDetail,
  stageLabel,
} from "./materializationProgress";

function run(overrides: Partial<TabularOntologyRun> = {}): TabularOntologyRun {
  return {
    id: "run-1",
    project_id: "p",
    datatable_id: "d",
    mapping_id: "m",
    source_transaction_id: null,
    schema_fingerprint: "f",
    status: "running",
    started_at: "2026-07-27T00:00:00Z",
    completed_at: null,
    row_count: 0,
    entity_count: 0,
    relationship_count: 0,
    failed_row_count: 0,
    failures: [],
    stage: null,
    rows_processed: 0,
    rows_total: 0,
    error: null,
    lease_expires_at: null,
    cancel_requested_at: null,
    execution_options: {},
    health: {
      phase: "running",
      stalled: false,
      lease_live: true,
      seconds_since_progress: 0,
      seconds_since_heartbeat: 0,
      deadline_at: null,
      seconds_remaining: null,
      attempt_count: 1,
      max_attempts: 3,
      blocked_reason: null,
      failure_kind: null,
      work_units_done: 0,
      work_units_total: null,
      work_unit: "rows",
    },
    ...overrides,
  };
}

describe("materialization progress", () => {
  it("formats phase counters using the selected application locale", () => {
    const previous = getActiveLocale();
    try {
      setActiveLocale("fr");
      const detail = phaseProgressDetail(
        run({
          stage: "reducing_time_series_properties",
          phase_progress: {
            stage: "reducing_time_series_properties",
            completed: 1234,
            total: 5678,
          },
        }),
      );
      expect(detail).toBe(
        `${(1234).toLocaleString("fr")} / ${(5678).toLocaleString("fr")} properties summarized`,
      );
    } finally {
      setActiveLocale(previous);
    }
  });
  it("shows property progress independently of source rows and keeps stalled labels readable", () => {
    const current = run({
      stage: "reducing_time_series_properties",
      rows_processed: 0,
      rows_total: 1_682_324,
      phase_progress: {
        stage: "reducing_time_series_properties",
        completed: 32,
        total: 555,
      },
    });
    expect(stageLabel(current)).toBe("Summarizing time-series properties");
    expect(phaseProgressDetail(current)).toBe("32 / 555 properties summarized");
    expect(progressFraction(current)).toBeCloseTo(32 / 555);
    expect(stageLabel({ ...current, status: "stalled" })).toBe(
      "Stalled at summarizing time-series properties",
    );
    const linking = run({ stage: "linking_time_series_values" });
    expect(stageLabel(linking)).toBe("Matching summaries to records");
    expect(progressFraction(linking)).toBeNull();
  });

  it("labels each worker stage in plain language", () => {
    expect(stageLabel(run({ status: "queued" }))).toBe("Queued");
    expect(stageLabel(run({ stage: "reading_rows" }))).toBe("Reading rows");
    expect(stageLabel(run({ stage: "preparing_rows" }))).toBe("Preparing rows");
    expect(stageLabel(run({ stage: "projecting_entities" }))).toBe(
      "Matching rows to entities",
    );
    expect(stageLabel(run({ stage: "writing_property_provenance" }))).toBe(
      "Recording property sources",
    );
    expect(stageLabel(run({ stage: "writing_time_series_refs" }))).toBe(
      "Linking time-series properties",
    );
    expect(stageLabel(run({ stage: "projecting_relationships" }))).toBe(
      "Linking related records",
    );
    expect(stageLabel(run({ stage: "syncing_property_values" }))).toBe(
      "Ready; indexing filters",
    );
    expect(stageLabel(run({ stage: "graph_ready_indexing_properties" }))).toBe(
      "Ready; indexing filters",
    );
    expect(stageLabel(run({ stage: "materializing_profiles" }))).toBe(
      "Refreshing entity profiles",
    );
    expect(stageLabel(run({ stage: "finalizing" }))).toBe("Finalizing");
  });

  it("falls back to a sane label for an unknown stage", () => {
    // New worker stages remain visible during rolling deployment.
    expect(stageLabel(run({ stage: "some_new_stage" }))).toBe("Some new stage");
  });

  it("uses the terminal result instead of a stale worker stage", () => {
    expect(stageLabel(run({ status: "completed", stage: "finalizing" }))).toBe(
      "Completed",
    );
    expect(
      stageLabel(run({ status: "completed_with_errors", stage: "finalizing" })),
    ).toBe("Completed with errors");
  });

  it("reports a fraction only when there is a real denominator", () => {
    // rows_total is 0 until the run is queued with the table's row count;
    // showing 0% then would look stalled rather than starting.
    expect(
      progressFraction(run({ rows_total: 0, rows_processed: 0 })),
    ).toBeNull();
    expect(
      progressFraction(
        run({
          stage: "persisting_entities",
          rows_total: 181753,
          rows_processed: 90876,
        }),
      ),
    ).toBeCloseTo(0.5, 2);
  });

  it("clamps a fraction that overshoots its denominator", () => {
    // Row counts come from two sources; a slight overshoot must not render
    // a bar wider than its track.
    expect(
      progressFraction(
        run({
          stage: "persisting_entities",
          rows_total: 100,
          rows_processed: 140,
        }),
      ),
    ).toBe(1);
  });

  it("never presents finished source rows as cleanup completion", () => {
    const value = run({
      stage: "cleaning_relationship_evidence",
      rows_processed: 450000,
      rows_total: 450000,
      phase_progress: {
        stage: "cleaning_relationship_evidence",
        completed: 543264,
        total: null,
        observed_at: "2026-09-07T03:00:00Z",
      },
    });
    expect(progressFraction(value)).toBeNull();
    expect(phaseProgress(value).completed).toBe(543264);
    expect(phaseProgressDetail(value)).toBe("543,264 evidence records checked");
  });

  it("uses existing telemetry from a worker without phase snapshots", () => {
    const value = run({
      stage: "cleaning_relationship_evidence",
      rows_processed: 450000,
      rows_total: 450000,
      execution_options: {
        stage_timings: {
          items: {
            "stale_cleanup.delete_relationship_outputs.scan_page": 543264,
          },
        },
      },
    });
    expect(progressFraction(value)).toBeNull();
    expect(phaseProgress(value).completed).toBe(543264);
  });

  it("ignores a snapshot from an earlier phase", () => {
    expect(
      progressFraction(
        run({
          stage: "materializing_profiles",
          rows_total: 100,
          rows_processed: 100,
          phase_progress: {
            stage: "persisting_entities",
            completed: 100,
            total: 100,
            observed_at: "2026-09-07T03:00:00Z",
          },
        }),
      ),
    ).toBeNull();
  });

  it("retains the failed phase when the terminal state replaces its label", () => {
    const value = run({
      status: "failed",
      stage: "failed",
      phase_progress: {
        stage: "cleaning_relationship_evidence",
        completed: 42,
        total: null,
      },
    });
    expect(materializationPhases(value)).toEqual([
      {
        stage: "cleaning_relationship_evidence",
        label: "Removing outdated relationship evidence",
        status: "Failed",
      },
    ]);
    expect(progressFraction(value)).toBeNull();
  });

  it("shows only observed steps and never infers completed work from stage order", () => {
    const value = run({
      stage: "writing_property_provenance",
      phase_progress: {
        stage: "writing_property_provenance",
        completed: 0,
        total: 10,
        attempt_steps_seconds: {
          projecting_entities: 1,
          writing_property_provenance: 0,
        },
      },
    });
    expect(materializationPhases(value).map((phase) => phase.status)).toEqual([
      "Current",
      "Observed",
    ]);
    value.stage = "projecting_entities";
    expect(materializationPhases(value).map((phase) => phase.status)).toEqual([
      "Current",
      "Observed",
    ]);
    value.stage = "stale_entity_key_candidates";
    expect(materializationPhases(value)[0]?.label).toBe(
      "Checking previous records",
    );
  });

  it("shows operational labels for internal preparation and completion steps", () => {
    for (const [stage, label] of Object.entries({
      "pre_core.context_setup": "Preparing run",
      "completion.flush_output_link": "Saving output links",
      entity_projection_columns: "Preparing record fields",
      checking_prepared_rows: "Checking saved input records",
      reusing_prepared_rows: "Reusing saved input records",
      discarding_incomplete_preparation: "Retiring incomplete saved inputs",
      checking_relationship_evidence: "Checking existing relationship sources",
      loading_relationship_targets: "Loading related records",
    }))
      expect(stageLabel(run({ stage }))).toBe(label);
  });

  it("explains why queued work is waiting", () => {
    const value = run({ status: "queued" });
    value.health.blocked_reason = "Waiting for worker update";
    expect(phaseProgressDetail(value)).toBe("Waiting for worker update");
    expect(materializationPhases(value)).toEqual([]);
  });

  it("shows where queued work stands on the shared worker", () => {
    expect(phaseProgressDetail(run({ status: "queued" }))).toBe(
      "Waiting for a worker",
    );
    expect(
      phaseProgressDetail(run({ status: "queued", queue_position: 0 })),
    ).toBe("Next in line for a worker");
    expect(
      phaseProgressDetail(run({ status: "queued", queue_position: 1 })),
    ).toBe("Waiting for a worker: 1 job ahead");
    expect(
      phaseProgressDetail(run({ status: "queued", queue_position: 1204 })),
    ).toBe("Waiting for a worker: 1,204 jobs ahead");
  });

  it("says when a run kept the last load because its rows had not changed", () => {
    const kept = run({
      status: "completed",
      rows_processed: 124,
      unchanged_input_of_run_id: "run-0",
    });
    expect(phaseProgressDetail(kept)).toBe(
      "No changes in its source rows: kept the last load's results",
    );
    expect(
      phaseProgressDetail({ ...kept, unchanged_input_of_run_id: null }),
    ).toBe("124 source rows processed");
  });

  it("keeps an admission or rollout reason ahead of the queue position", () => {
    const value = run({ status: "queued", queue_position: 3 });
    value.health.blocked_reason = "Waiting for worker update";
    expect(phaseProgressDetail(value)).toBe("Waiting for worker update");
  });

  it("adds about how long until queued work starts", () => {
    expect(
      phaseProgressDetail(
        run({
          status: "queued",
          queue_position: 0,
          estimated_wait_seconds: 20,
        }),
      ),
    ).toBe("Next in line for a worker (starts in under a minute)");
    expect(
      phaseProgressDetail(
        run({
          status: "queued",
          queue_position: 2,
          estimated_wait_seconds: 90,
        }),
      ),
    ).toBe("Waiting for a worker: 2 jobs ahead (starts in about 2 minutes)");
    const blocked = run({ status: "queued", estimated_wait_seconds: 400 });
    blocked.health.blocked_reason =
      "another materialization in this project holds admission";
    expect(phaseProgressDetail(blocked)).toBe(
      "another materialization in this project holds admission (starts in about 7 minutes)",
    );
  });

  it("words the estimate by its size and leaves it out when unknown", () => {
    expect(estimatedStart(null)).toBeNull();
    expect(estimatedStart(undefined)).toBeNull();
    expect(estimatedStart(0)).toBe("starts in under a minute");
    expect(estimatedStart(75)).toBe("starts in about 1 minute");
    expect(estimatedStart(59 * 60)).toBe("starts in about 59 minutes");
    expect(estimatedStart(3576)).toBe("starts in about 60 minutes");
    expect(estimatedStart(2.5 * 3600)).toBe("starts in about 2.5 hours");
    expect(
      phaseProgressDetail(run({ status: "queued", queue_position: 1 })),
    ).toBe("Waiting for a worker: 1 job ahead");
  });

  it("treats every terminal status as terminal", () => {
    expect(isTerminal(run({ status: "completed" }))).toBe(true);
    expect(isTerminal(run({ status: "completed_with_errors" }))).toBe(true);
    expect(isTerminal(run({ status: "failed" }))).toBe(true);
    expect(isTerminal(run({ status: "cancelled" }))).toBe(true);
    expect(isTerminal(run({ status: "queued" }))).toBe(false);
    expect(isTerminal(run({ status: "running" }))).toBe(false);
  });

  it("keeps a terminal parent active until property indexing is terminal", () => {
    expect(
      isTerminal(
        run({
          status: "completed",
          property_index: { status: "running" },
        }),
      ),
    ).toBe(false);
    expect(
      stageLabel(
        run({
          status: "completed",
          property_index: { status: "running" },
        }),
      ),
    ).toBe("Indexing properties");
    expect(
      isTerminal(
        run({
          status: "completed",
          property_index: { status: "completed" },
        }),
      ),
    ).toBe(true);
    expect(
      stageLabel(
        run({
          status: "completed",
          property_index: { status: "failed", error: "index write failed" },
        }),
      ),
    ).toBe("Property indexing failed");
  });

  it("keeps a stalled run in flight and names where it stopped", () => {
    // The backend flags a live-but-silent run 'stalled'. If the UI treated
    // that as finished it would stop polling, stop offering Cancel and drop
    // the run off the screen at exactly the moment it went wrong -- worse
    // than the spinner it replaced.
    expect(isTerminal(run({ status: "stalled" }))).toBe(false);
    expect(isTabularRunActive("stalled")).toBe(true);
    expect(isTabularRunActive("queued")).toBe(true);
    expect(isTabularRunActive("running")).toBe(true);
    expect(isTabularRunActive("completed")).toBe(false);
    // Never "Working": a stalled run is not working.
    expect(stageLabel(run({ status: "stalled", stage: "reading_rows" }))).toBe(
      "Stalled at reading rows",
    );
    expect(stageLabel(run({ status: "stalled", stage: null }))).toBe("Stalled");
  });

  it("does not complete the parent while a property-index child is active", () => {
    const parentStatuses = [
      "completed",
      "completed_with_errors",
      "failed",
      "cancelled",
    ];
    const childStatuses = ["queued", "running", "stalled"];
    for (const status of parentStatuses) {
      for (const childStatus of childStatuses) {
        expect(
          isTerminal(run({ status, property_index: { status: childStatus } })),
        ).toBe(false);
      }
    }
    for (const status of parentStatuses) {
      for (const childStatus of [
        "completed",
        "completed_with_errors",
        "failed",
        "cancelled",
      ]) {
        expect(
          isTerminal(run({ status, property_index: { status: childStatus } })),
        ).toBe(true);
      }
    }
  });
});

describe("pollRunUntilTerminal", () => {
  beforeEach(() => vi.resetModules());
  afterEach(() => vi.restoreAllMocks());

  it("polls until terminal and pushes every update", async () => {
    const states = [
      run({ status: "queued", stage: "queued" }),
      run({
        status: "running",
        stage: "projecting_entities",
        rows_processed: 50,
      }),
      run({ status: "completed", entity_count: 40623 }),
    ];
    let call = 0;
    vi.doMock("./api", async () => {
      const actual = await vi.importActual<typeof import("./api")>("./api");
      return {
        ...actual,
        getTabularMaterializationRun: vi.fn(async () => states[call++]),
      };
    });
    const { pollRunUntilTerminal } = await import("./materializationProgress");

    const seen: string[] = [];
    const final = await pollRunUntilTerminal(
      "run-1",
      (r) => seen.push(r.status),
      { intervalMs: 0 },
    );

    expect(seen).toEqual(["queued", "running", "completed"]);
    expect(final.entity_count).toBe(40623);
  });

  it("continues polling after the parent completes while its child is active", async () => {
    const states = [
      run({ status: "completed", property_index: { status: "running" } }),
      run({ status: "completed", property_index: { status: "completed" } }),
    ];
    let call = 0;
    vi.doMock("./api", async () => {
      const actual = await vi.importActual<typeof import("./api")>("./api");
      return {
        ...actual,
        getTabularMaterializationRun: vi.fn(async () => states[call++]),
      };
    });
    const { pollRunUntilTerminal } = await import("./materializationProgress");

    const seen: string[] = [];
    const final = await pollRunUntilTerminal(
      "run-1",
      (current) => seen.push(current.property_index?.status ?? "missing"),
      { intervalMs: 0 },
    );

    expect(seen).toEqual(["running", "completed"]);
    expect(final.property_index?.status).toBe("completed");
  });

  it("retries transient poll failures instead of failing the run", async () => {
    // The work continues in the worker whether or not this browser is
    // watching, so a failed request must not be reported as a failed
    // materialization.
    let call = 0;
    vi.doMock("./api", async () => {
      const actual = await vi.importActual<typeof import("./api")>("./api");
      return {
        ...actual,
        getTabularMaterializationRun: vi.fn(async () => {
          call += 1;
          if (call <= 2) throw new Error("network blip");
          return run({ status: "completed" });
        }),
      };
    });
    const { pollRunUntilTerminal } = await import("./materializationProgress");

    const final = await pollRunUntilTerminal("run-1", () => {}, {
      intervalMs: 0,
    });
    expect(final.status).toBe("completed");
  });

  it("throws instead of returning a nonterminal run when watching times out", async () => {
    vi.doMock("./api", async () => {
      const actual = await vi.importActual<typeof import("./api")>("./api");
      return {
        ...actual,
        getTabularMaterializationRun: vi.fn(async () =>
          run({ status: "running", stage: "persisting_entities" }),
        ),
      };
    });
    const { pollRunUntilTerminal } = await import("./materializationProgress");

    await expect(
      pollRunUntilTerminal("run-1", () => {}, {
        intervalMs: 0,
        maxWaitMs: -1,
      }),
    ).rejects.toThrow("the run is still active");
  });
});

it("shows exact record-source cleanup without treating completed input as its total", () => {
  const value = run({
    stage: "cleaning_record_sources",
    rows_processed: 450000,
    rows_total: 450000,
    phase_progress: {
      stage: "cleaning_record_sources",
      completed: 5000,
      total: null,
    } as TabularOntologyRun["phase_progress"],
  });
  expect(stageLabel(value)).toBe("Removing outdated record sources");
  expect(progressFraction(value)).toBeNull();
  expect(phaseProgressDetail(value)).toBe("5,000 processed in this step");
});

describe("native relationship progress", () => {
  it.each([
    ["preparing_relationship_records", "Preparing records for relationships"],
    ["matching_relationship_sources", "Matching relationship sources"],
    ["checking_relationship_source_coverage", "Checking relationship sources"],
    ["matching_relationship_targets", "Matching related records"],
    ["linking_relationship_records", "Building relationships"],
    ["checking_relationship_values", "Checking relationship values"],
    ["consolidating_relationship_values", "Consolidating relationship values"],
    ["saving_relationship_observations", "Saving relationship observations"],
  ])("labels %s without leaking internal scan names", (stage, label) => {
    expect(stageLabel(run({ stage }))).toBe(label);
  });

  it("does not turn finished source rows into a complete relationship phase", () => {
    const value = run({
      stage: "saving_relationship_observations",
      rows_processed: 450000,
      rows_total: 450000,
      phase_progress: {
        stage: "saving_relationship_observations",
        completed: 5000,
        total: null,
      } as TabularOntologyRun["phase_progress"],
    });
    expect(progressFraction(value)).toBeNull();
    expect(phaseProgressDetail(value)).toBe("5,000 processed in this step");
  });
});

it("names durable source index construction", () => {
  expect(stageLabel(run({ stage: "indexing_source_records" }))).toBe(
    "Indexing source records",
  );
});
