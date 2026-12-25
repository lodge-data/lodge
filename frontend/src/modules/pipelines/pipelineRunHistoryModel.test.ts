import { describe, expect, it } from "vitest";

import {
  compareStepWithPrevious,
  firstFailedStep,
  groupRepeatedFailures,
  previousSuccessfulRun,
  runMatchesStatusFilter,
  stepTimelineBar,
  stepVolume,
  stepsInRunOrder,
} from "./pipelineRunHistoryModel";
import { testRun, testStep } from "./pipelineRunHistoryTestRuns";

const failedStep = testStep({ node_key: "score", status: "failed" });

describe("groupRepeatedFailures", () => {
  it("collapses back-to-back identical failures and keeps every run reachable", () => {
    const runs = [
      testRun({ id: "a", status: "failed", terminal_error_summary: "boom", nodes: [failedStep] }),
      testRun({ id: "b", status: "failed", terminal_error_summary: "boom", nodes: [failedStep] }),
      testRun({ id: "c", status: "failed", terminal_error_summary: "boom", nodes: [failedStep] }),
      testRun({ id: "d", status: "succeeded" }),
      testRun({ id: "e", status: "failed", terminal_error_summary: "boom", nodes: [failedStep] }),
    ];
    const groups = groupRepeatedFailures(runs);
    expect(groups.map((group) => group.run.id)).toEqual(["a", "d", "e"]);
    expect(groups[0].repeats.map((run) => run.id)).toEqual(["b", "c"]);
    expect(groups.flatMap((group) => [group.run, ...group.repeats])).toHaveLength(5);
  });

  it("keeps failures with different errors, triggers or failing steps apart", () => {
    const runs = [
      testRun({ id: "a", status: "failed", terminal_error_summary: "boom" }),
      testRun({ id: "b", status: "failed", terminal_error_summary: "other" }),
      testRun({ id: "c", status: "failed", terminal_error_summary: "other", trigger_reason: "cron" }),
      testRun({
        id: "d",
        status: "failed",
        terminal_error_summary: "other",
        trigger_reason: "cron",
        nodes: [failedStep],
      }),
    ];
    expect(groupRepeatedFailures(runs).every((group) => group.repeats.length === 0)).toBe(true);
  });

  it("never collapses successes", () => {
    const runs = [testRun({ id: "a" }), testRun({ id: "b" })];
    expect(groupRepeatedFailures(runs)).toHaveLength(2);
  });
});

describe("runMatchesStatusFilter", () => {
  it("treats blocked as a failure and approval waits as in progress", () => {
    expect(runMatchesStatusFilter(testRun({ status: "blocked" }), "failed")).toBe(true);
    expect(runMatchesStatusFilter(testRun({ status: "awaiting_approval" }), "running")).toBe(true);
    expect(runMatchesStatusFilter(testRun({ status: "failed" }), "succeeded")).toBe(false);
    expect(runMatchesStatusFilter(testRun({ status: "failed" }), "all")).toBe(true);
  });
});

describe("step order and timeline", () => {
  const run = testRun({
    started_at: "2026-10-30T14:00:00Z",
    completed_at: "2026-10-30T14:01:40Z",
    nodes: [
      testStep({ node_key: "never", status: "skipped", started_at: null, completed_at: null }),
      testStep({
        node_key: "second",
        status: "failed",
        started_at: "2026-10-30T14:00:50Z",
        completed_at: "2026-10-30T14:01:40Z",
      }),
      testStep({ node_key: "first" }),
    ],
  });

  it("orders steps by when they started, never-started last", () => {
    expect(stepsInRunOrder(run).map((step) => step.node_key)).toEqual([
      "first",
      "second",
      "never",
    ]);
  });

  it("places bars as fractions of the run", () => {
    const [first, second, never] = stepsInRunOrder(run);
    expect(stepTimelineBar(run, first, 0)).toEqual({ offset: 0, width: 0.5 });
    expect(stepTimelineBar(run, second, 0)).toEqual({ offset: 0.5, width: 0.5 });
    expect(stepTimelineBar(run, never, 0)).toBeNull();
  });

  it("finds the first failed step", () => {
    expect(firstFailedStep(run)?.node_key).toBe("second");
    expect(firstFailedStep(testRun())).toBeNull();
  });
});

describe("comparison with the previous run", () => {
  it("compares with the last successful run, skipping failures, live and withheld runs", () => {
    const current = testRun({ id: "now" });
    const runs = [
      current,
      testRun({ id: "live", completed_at: null, status: "running" }),
      testRun({ id: "broken", status: "failed" }),
      testRun({ id: "hidden", content_withheld: true }),
      testRun({ id: "before" }),
    ];
    expect(previousSuccessfulRun(runs, current)?.id).toBe("before");
    expect(previousSuccessfulRun(runs, runs[4])).toBeNull();
  });

  it("reports row changes per step and marks new steps", () => {
    const previous = testRun({
      nodes: [testStep({ node_key: "ingest", counts: { row_count: 120 } })],
    });
    const now = testStep({ node_key: "ingest", counts: { row_count: 90 } });
    expect(compareStepWithPrevious(now, previous)).toEqual({ kind: "changed", delta: -30 });
    expect(compareStepWithPrevious(testStep({ node_key: "added" }), previous)).toEqual({
      kind: "new",
    });
    expect(compareStepWithPrevious(now, null)).toBeNull();
  });

  it("does not subtract files from rows", () => {
    const previous = testRun({
      nodes: [testStep({ node_key: "ingest", counts: { processed_files: 4 } })],
    });
    const now = testStep({ node_key: "ingest", counts: { row_count: 90 } });
    expect(compareStepWithPrevious(now, previous)).toEqual({ kind: "changed", delta: null });
  });

  it("reads the main volume figure from step counts", () => {
    expect(stepVolume(testStep({ counts: { rows_processed: "12" } }))).toEqual({
      value: 12,
      unit: "rows",
    });
    expect(stepVolume(testStep({ counts: { entity_count: 3 } }))).toEqual({
      value: 3,
      unit: "records",
    });
    expect(stepVolume(testStep({ counts: {} }))).toBeNull();
  });
});
