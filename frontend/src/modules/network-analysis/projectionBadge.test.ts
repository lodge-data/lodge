import { describe, expect, it } from "vitest";
import type {
  GraphProjectionExecutionStatus,
  GraphProjectionMeta,
} from "./graph-types";
import {
  projectionBusy,
  projectionExecutionActive,
  projectionLabel,
} from "./projectionBadge";

type Status = GraphProjectionMeta["status"];
type ExecutionStatus = GraphProjectionExecutionStatus;

function meta(status: Status, execution?: ExecutionStatus): GraphProjectionMeta {
  return {
    status,
    execution: execution
      ? ({ status: execution } as GraphProjectionMeta["execution"])
      : undefined,
  };
}

describe("projectionLabel", () => {
  it.each<[ExecutionStatus | undefined]>([
    [undefined],
    ["queued"],
    ["running"],
    ["succeeded"],
    ["dead_letter"],
    ["cancelled"],
  ])("reads fresh whatever the execution (%s)", (execution) => {
    expect(projectionLabel(meta("fresh", execution))).toBe("Projection fresh");
    expect(projectionBusy(meta("fresh", execution), false)).toBe(false);
  });

  it("shows no badge without a projection or for a filtered view", () => {
    expect(projectionLabel(undefined)).toBeNull();
    expect(projectionLabel(null)).toBeNull();
    expect(projectionLabel(meta("filtered", "running"))).toBeNull();
  });

  it.each<[Status, ExecutionStatus, string]>([
    ["stale", "queued", "Projection queued"],
    ["stale", "running", "Projection running"],
    ["missing", "queued", "Projection queued"],
    ["missing", "running", "Projection running"],
  ])("a %s projection with a %s build is in progress", (status, execution, label) => {
    expect(projectionLabel(meta(status, execution))).toBe(label);
    expect(projectionBusy(meta(status, execution), false)).toBe(true);
  });

  it.each<[Status, ExecutionStatus | undefined, string]>([
    ["stale", undefined, "Projection stale"],
    ["stale", "succeeded", "Projection stale"],
    ["stale", "cancelled", "Projection stale"],
    ["missing", undefined, "Projection missing"],
    ["stale", "dead_letter", "Projection failed"],
    ["missing", "dead_letter", "Projection failed"],
  ])("a %s projection with no active build (%s) does not spin", (status, execution, label) => {
    expect(projectionLabel(meta(status, execution))).toBe(label);
    expect(projectionBusy(meta(status, execution), false)).toBe(false);
  });
});

describe("projectionBusy", () => {
  it("spins for the viewer's own recompute request", () => {
    expect(projectionBusy(meta("fresh"), true)).toBe(true);
    expect(projectionBusy(meta("stale", "dead_letter"), true)).toBe(true);
    expect(projectionBusy(undefined, true)).toBe(true);
  });

  it("is idle without a projection", () => {
    expect(projectionBusy(undefined, false)).toBe(false);
    expect(projectionExecutionActive(null)).toBe(false);
  });
});
