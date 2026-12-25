import { renderToStaticMarkup } from "react-dom/server";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it } from "vitest";

import type { ModelRun, ModelVersion } from "./api";
import { MetricChart } from "./MetricChart";
import { RunComparisonTable } from "./RunComparisonTable";
import { ModelApprovalRequirements } from "./RunConfiguration";
import type { ModelOutput, RunTracking } from "./trackingApi";

function run(id: string, parameters: Record<string, unknown>, loss: number[]): RunTracking {
  return {
    run: {
      id,
      run_kind: "train",
      status: "succeeded",
      started_at: "2026-10-19T00:00:00Z",
      completed_at: "2026-10-19T00:02:05Z",
      actual_cost_microusd: 450_000,
      accrued_cost_microusd: 0,
      cost_currency: "USD",
    } as ModelRun,
    parameters,
    summary_metrics: { accuracy: 0.97, note: "text" },
    series: [
      {
        name: "loss",
        points: loss.map((value, step) => ({ step, value, logged_at: "2026-10-19T00:00:00Z" })),
      },
    ],
  };
}

const point = (step: number, value: number) => ({ step, value, logged_at: "2026-10-19T00:00:00Z" });

const output: ModelOutput = {
  table_id: "table-1",
  display_name: "possessions game 1",
  row_count: 3,
  run_id: "aaaaaaaa-1",
  run_kind: "batch_predict",
  model_version_id: null,
  created_at: "2026-10-19T00:00:00Z",
};

describe("RunComparisonTable", () => {
  it("shows the current approval thresholds independently from job success", () => {
    const markup = renderToStaticMarkup(<ModelApprovalRequirements
      policy={{ metric_thresholds: { heldout_pass: { min: 1 }, error_s: { max: 0.5 } } }} />);
    expect(markup).toContain("heldout_pass");
    expect(markup).toContain("≥ 1");
    expect(markup).toContain("≤ 0.5");
  });

  it("shows evaluation evidence, exact input snapshot, scoring code and unreported metrics", () => {
    const evaluated = run("evaluation", {}, []);
    evaluated.run = { ...evaluated.run, run_kind: "evaluate", source_model_version_id: "v16",
      input_bindings: [{ role: "evaluation", table_id: "holdout", transaction_id: "frozen-snapshot",
        display_name: "Held-out labels", row_count: 151 }] };
    evaluated.summary_metrics = { label_sets_not_worse: 0, crossing_mae_s: 0.4966 };
    const trained = run("training", {}, []);
    trained.summary_metrics = { train_loss: 0.12 };
    const markup = renderToStaticMarkup(
      <MemoryRouter>
        <RunComparisonTable projectId="project-1" tracked={[evaluated, trained]}
          outputs={[]} colorOf={() => "red"} metricFilter="label_sets"
          versions={[{ id: "v16", version: 16, artifact_sha256: "artifact-hash",
            model_id: "model", state: "candidate", runtime_kind: "approved_custom",
            source_kind: "training_run", training_run_id: "training", artifact_size_bytes: 100,
            manifest_sha256: "manifest", environment_lock_sha256: null, metrics_summary: {},
            approval_evaluation_run_id: null, approved_at: null, created_at: "2026-10-22T00:00:00Z",
            training_summary: { bundle: { entrypoint: [], filename: "model.tar.gz", format: "tar.gz",
              entrypoints: { evaluate: ["python", "-m", "scoring.evaluate"] } } } } satisfies ModelVersion]} />
      </MemoryRouter>,
    );
    expect(markup).toContain("Version 16");
    expect(markup).toContain('href="/projects/project-1/tables/holdout"');
    expect(markup).toContain("151 rows");
    expect(markup).toContain("frozen-snapshot");
    expect(markup).toContain("python -m scoring.evaluate");
    expect(markup).toContain("label_sets_not_worse");
    expect(markup).toContain('class="font-mono">0</span>');
    expect(markup).toContain("Not logged");
    expect(markup).not.toContain("crossing_mae_s");
    expect(markup).not.toContain("train_loss");
  });

  it("compares runs on what differs and links each output table", () => {
    const markup = renderToStaticMarkup(
      <MemoryRouter>
        <RunComparisonTable
          projectId="project-1"
          tracked={[run("aaaaaaaa-1", { lr: 0.1, depth: 3 }, [1, 0.5]), run("bbbbbbbb-2", { lr: 0.01, depth: 3 }, [1, 0.4])]}
          outputs={[output]}
          colorOf={() => "red"}
        />
      </MemoryRouter>,
    );
    expect(markup).toContain(">lr<");
    expect(markup).not.toContain(">depth<");
    expect(markup).toContain("2m 5s");
    expect(markup).toContain("0.5");
    expect(markup).toContain("0.4");
    expect(markup).toContain("accuracy");
    expect(markup).not.toContain(">note<");
    expect(markup).toContain('href="/projects/project-1/tables/table-1"');
  });
});

describe("MetricChart", () => {
  it("draws one line per run", () => {
    const markup = renderToStaticMarkup(
      <MetricChart
        name="loss"
        lines={[
          { runId: "a", label: "train a", color: "red", points: [point(0, 1), point(1, 0.5)] },
          { runId: "b", label: "train b", color: "blue", points: [point(0, 2)] },
        ]}
      />,
    );
    expect(markup.match(/<polyline/g)).toHaveLength(2);
    expect(markup).toContain('data-testid="metric-chart-loss"');
  });
});
