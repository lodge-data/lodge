import { describe, expect, it } from "vitest";

import type { EntityResolutionRun } from "@/modules/admin/entityResolutionTypes";
import {
  RESOLUTION_STEPS,
  activeResolutionRun,
  resolutionProgressView,
} from "./resolutionRunProgress";

const NOW = new Date("2026-09-01T02:10:00Z").getTime();

function run(overrides: Partial<EntityResolutionRun>): EntityResolutionRun {
  return {
    id: "run-1",
    project_id: "project-1",
    contract_id: "contract-1",
    contract_version: 3,
    entity_type_name: "game",
    status: "running",
    engine: "sql_deterministic",
    counts: {},
    progress: {},
    error_text: null,
    started_at: "2026-09-01T02:08:00Z",
    completed_at: null,
    created_at: "2026-09-01T02:07:00Z",
    ...overrides,
    updated_at: overrides.updated_at ?? "2026-09-01T02:09:55Z",
  };
}

describe("resolutionProgressView", () => {
  it("names the complete operator workflow in execution order", () => {
    expect(RESOLUTION_STEPS.map((step) => step.label)).toEqual([
      "Prepare",
      "Embed",
      "Find pairs",
      "Score",
      "Decide",
      "Merge",
      "Finish",
    ]);
  });

  it("explains why a queued run has not started", () => {
    expect(
      resolutionProgressView(
        run({ status: "queued", started_at: null, progress: {} }),
        NOW,
      ),
    ).toEqual({
      title: "Waiting for a worker",
      detail: "Queued for 3m 0s. Starts when a resolution worker is available.",
      stepLabel: "Queued",
      updatedLabel: null,
    });
  });

  it("explains that a pending follow-up waits for the current run", () => {
    expect(
      resolutionProgressView(
        run({ status: "pending", started_at: null, progress: {} }),
        NOW,
      ),
    ).toEqual({
      title: "Waiting for the current run",
      detail:
        "A source refresh added or changed entities. Starts when the current run for this type finishes.",
      stepLabel: "Pending",
      updatedLabel: null,
    });
  });

  it("shows the exact preflight operation without claiming the stage is complete", () => {
    const view = resolutionProgressView(
      run({
        progress: {
          stage: "preflight",
          stage_index: 1,
          stage_total: 7,
          updated_at: "2026-09-01T02:09:55Z",
          detail: {
            operation: "identifier_claim_backfill",
            operation_completed: 230_000,
            operation_total: 460_000,
            operation_unit: "claims",
            operation_started_at: "2026-09-01T02:09:00Z",
          },
        },
      }),
      NOW,
    );

    expect(view.title).toBe("Preparing project data");
    expect(view.detail).toBe(
      "Rebuilding identifier claims · 230,000 of 460,000 claims · 1m 0s elapsed",
    );
    expect(view.stepLabel).toBe("Step 1 of 7");
    expect(view.updatedLabel).toBe("5s");
  });

  it("uses existing embedding counters when no operation payload is present", () => {
    const view = resolutionProgressView(
      run({
        progress: {
          stage: "embedding",
          stage_index: 2,
          stage_total: 7,
          detail: { entities_embedded: 25, entities_total: 100 },
        },
      }),
      NOW,
    );

    expect(view.detail).toBe("25 of 100 items · 2m 0s elapsed");
  });

  it("describes an operation without inventing unknown counts", () => {
    const view = resolutionProgressView(
      run({
        progress: {
          stage: "preflight",
          stage_index: 1,
          stage_total: 7,
          detail: { operation: "identity_statistics" },
        },
      }),
      NOW,
    );

    expect(view.detail).toBe("Calculating identity statistics · 2m 0s elapsed");
  });
});

it("labels the current convergence pass without claiming a final candidate total", () => {
  const view = resolutionProgressView(
    run({
      progress: {
        stage: "scoring",
        detail: { pass_number: 3, pairs_scored: 4899, pairs_total: 4935 },
      },
    }),
    NOW,
  );
  expect(view.title).toBe("Pass 3 · Scoring candidates");
  expect(view.detail).toContain("4,899 scored · 4,935 candidates found so far");
});

it("explains potential M3 startup only while learned scoring awaits its first scores", () => {
  const active = run({
    engine: "learned_cross_encoder",
    progress: {
      stage: "scoring",
      detail: { pairs_scored: 0, pairs_total: 100 },
    },
  });
  expect(resolutionProgressView(active, NOW).detail).toContain(
    "around 10 minutes",
  );
  expect(
    resolutionProgressView({ ...active, engine: "sql_deterministic" }, NOW)
      .detail,
  ).not.toContain("M3");
  expect(
    resolutionProgressView(
      {
        ...active,
        progress: {
          stage: "scoring",
          detail: { pairs_scored: 5, pairs_total: 100 },
        },
      },
      NOW,
    ).detail,
  ).not.toContain("M3");
  expect(
    resolutionProgressView({ ...active, status: "cancelling" }, NOW).detail,
  ).not.toContain("M3");
});

describe("activeResolutionRun", () => {
  it("follows the working run over the follow-up waiting behind it", () => {
    const pending = run({ id: "follow-up", status: "pending" });
    const running = run({ id: "current", status: "running" });

    expect(activeResolutionRun([pending, running])?.id).toBe("current");
  });

  it("follows a pending follow-up when nothing else is working", () => {
    const pending = run({ id: "follow-up", status: "pending" });
    const done = run({ id: "done", status: "completed" });

    expect(activeResolutionRun([pending, done])?.id).toBe("follow-up");
    expect(activeResolutionRun([done])).toBeNull();
  });
});
