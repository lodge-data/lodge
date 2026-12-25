import { describe, expect, it } from "vitest";

import type { ModelRun } from "./api";
import type { RunTracking } from "./trackingApi";
import {
  axisTicks,
  differingParameters,
  defaultComparedRuns,
  finalValue,
  formatMetricValue,
  linesFor,
  metricNames,
  runSeconds,
} from "./trackingPresentation";

function entry(id: string, parameters: Record<string, unknown>, loss: number[]): RunTracking {
  return {
    run: { id, run_kind: "train" } as ModelRun,
    parameters,
    summary_metrics: {},
    series: [
      {
        name: "loss",
        points: loss.map((value, step) => ({ step, value, logged_at: "2026-10-19T00:00:00Z" })),
      },
    ],
  };
}

describe("run tracking presentation", () => {
  const a = entry("aaaaaaaa-1", { lr: 0.1, depth: 3 }, [1, 0.5]);
  const b = entry("bbbbbbbb-2", { lr: 0.01, depth: 3 }, [1, 0.7, 0.4]);

  it("lists metric names once and colors a run by its identity", () => {
    expect(metricNames([a, b])).toEqual(["loss"]);
    const lines = linesFor("loss", [a, b], (id) => (id === a.run.id ? "red" : "blue"));
    expect(lines.map((line) => [line.runId, line.color, line.points.length])).toEqual([
      [a.run.id, "red", 2],
      [b.run.id, "blue", 3],
    ]);
    expect(linesFor("accuracy", [a, b], () => "x")).toEqual([]);
  });

  it("starts with comparable runs while leaving other kinds available", () => {
    const runs = ["evaluate", "train", "batch_predict", "evaluate", "evaluate", "evaluate"]
      .map((run_kind, index) => ({ id: String(index), run_kind }) as ModelRun);
    expect(defaultComparedRuns(runs)).toEqual(["0", "3", "4"]);
    expect(defaultComparedRuns([])).toEqual([]);
  });

  it("reads the last step as the final value", () => {
    expect(finalValue(b.series[0])).toBe(0.4);
    expect(finalValue(undefined)).toBeNull();
  });

  it("shows only the parameters that differ", () => {
    expect(differingParameters([a, b])).toEqual(["lr"]);
    expect(differingParameters([a])).toEqual([]);
  });

  it("formats values and ticks", () => {
    expect(formatMetricValue(0.123456)).toBe("0.123");
    expect(formatMetricValue(12.5)).toBe("12.5");
    expect(formatMetricValue(12345.6)).toBe("12346");
    expect(axisTicks(0, 1)).toEqual([0, 0.2, 0.4, 0.6, 0.8, 1]);
    expect(axisTicks(3, 3)).toEqual([3]);
  });

  it("measures a finished run from its own timestamps", () => {
    const run = {
      started_at: "2026-10-19T00:00:00Z",
      completed_at: "2026-10-19T00:01:30Z",
    } as ModelRun;
    expect(runSeconds(run)).toBe(90);
    expect(runSeconds({ started_at: null, completed_at: null } as ModelRun)).toBeNull();
  });
});
