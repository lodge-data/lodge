import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { ModelAsset, ModelDeployment, ModelServingCapacity } from "./api";
import {
  coerceModelRows,
  displayModelValue,
  ModelInputCoercionError,
  emptyModelInputRow,
} from "./modelInferencePresentation";
import { ModelServingWorkbench } from "./ModelServingWorkbench";

const model: ModelAsset = {
  id: "model-1",
  project_id: "project-1",
  project_branch_id: null,
  name: "Churn",
  description: null,
  task_type: "classification",
  target_column: "churned",
  entity_key_column: null,
  event_time_column: null,
  input_schema: {
    columns: [
      { name: "tenure", dtype: "float64" },
      { name: "premium", dtype: "bool" },
      { name: "segment", dtype: "string" },
    ],
  },
  output_schema: { columns: [{ name: "prediction", dtype: "string" }] },
  training_spec: {},
  release_policy: {},
  config_version: 1,
  created_at: "2026-08-26T00:00:00Z",
  updated_at: "2026-08-26T00:00:00Z",
};

const deployment: ModelDeployment = {
  id: "deployment-1",
  model_id: model.id,
  model_version_id: "version-1",
  model_release_id: "release-1",
  project_id: model.project_id,
  serving_profile_id: "profile-1",
  channel: "production",
  status: "ready",
  phase: "ready_scale_to_zero",
  progress: { percent: 100 },
  provider: "azure_container_apps",
  region: "centralus",
  min_replicas: 0,
  max_replicas: 3,
  accrued_cost_microusd: 120,
  actual_cost_microusd: null,
  cost_currency: "USD",
  cost_reconciliation_status: "pending",
  cancel_requested_at: null,
  provisioned_at: "2026-08-26T00:01:00Z",
  stopped_at: null,
  terminal_error_code: null,
  terminal_error_message: null,
  created_at: "2026-08-26T00:00:00Z",
  updated_at: "2026-08-26T00:01:00Z",
};

const capacity: ModelServingCapacity = {
  policy_id: "policy-1",
  policy_scope: "project",
  month_start: "2026-08-01T00:00:00Z",
  monthly_budget_microusd: 10_000_000,
  monthly_committed_microusd: 120,
  monthly_remaining_microusd: 9_999_880,
  active_deployments: 1,
  max_active_deployments: 3,
  concurrent_requests: 0,
  max_concurrent_requests: 10,
  requests_last_minute: 0,
  max_requests_per_minute: 60,
  requests_today: 0,
  max_requests_per_day: 1000,
  profiles: [
    {
      id: "profile-1",
      name: "small-cpu",
      display_name: "Small CPU",
      provider: "azure_container_apps",
      region: "centralus",
      runtime_kind: "builtin_tabular",
      workload_profile_name: "Consumption",
      cpu_millicores: 500,
      memory_mib: 1024,
      accelerator_name: null,
      accelerator_count: 0,
      accelerator_memory_mib: 0,
      gpu_rate_microusd_per_second: 0,
      rate_source: "azure_public_payg_estimate",
      rate_updated_at: "2026-08-29T00:00:00Z",
      max_replicas: 3,
      concurrent_requests: 4,
      request_timeout_seconds: 30,
      max_request_rows: 100,
      max_request_bytes: 100_000,
      request_cost_ceiling_microusd: 500,
    },
  ],
};

describe("ModelServingWorkbench", () => {
  it("shows scale-to-zero, quota, cost, and schema-driven inference controls", () => {
    const markup = renderToStaticMarkup(
      <ModelServingWorkbench
        model={model}
        capacity={capacity}
        deployments={[deployment]}
        releases={[
          {
            id: "release-1",
            model_id: model.id,
            model_version_id: "version-1",
            channel: "production",
            released_at: "2026-08-26T00:00:00Z",
            superseded_at: null,
          },
        ]}
        onChanged={vi.fn()}
      />,
    );
    expect(markup).toContain("Scales to zero when idle");
    expect(markup).toContain("0–3");
    expect(markup).toContain("tenure");
    expect(markup).toContain("premium");
    expect(markup).toContain("Run prediction");
  });

  it("coerces declared inputs and rejects malformed numeric data", () => {
    expect(
      coerceModelRows(model, [
        { tenure: "12.5", premium: "true", segment: "A" },
      ]),
    ).toEqual([{ tenure: 12.5, premium: true, segment: "A" }]);
    try {
      coerceModelRows(model, [
        { tenure: "bad", premium: "false", segment: "A" },
      ]);
      throw new Error("expected numeric coercion to fail");
    } catch (error) {
      expect(error).toBeInstanceOf(ModelInputCoercionError);
      expect(error).toMatchObject({ rowNumber: 1, columnName: "tenure" });
    }
  });

  it("formats complete nested values as readable facts rather than raw JSON", () => {
    expect(displayModelValue({ yes: 0.9, no: 0.1 })).toBe("yes: 0.9 · no: 0.1");
    expect(displayModelValue(["first", "second", "third"])).toBe(
      "first, second, third",
    );
  });

  it("provides usable inputs for managed string and object array schemas", () => {
    const encoder = { ...model, input_schema: { type: "array", items: { type: "string" } } };
    const scorer = { ...model, input_schema: { type: "array", items: { type: "object", required: ["left_text", "right_text"] } } };
    expect(emptyModelInputRow(encoder)).toEqual({ text: "" });
    expect(coerceModelRows(encoder, [{ text: "Full input" }])).toEqual([{ text: "Full input" }]);
    expect(emptyModelInputRow(scorer)).toEqual({ left_text: "", right_text: "" });
    expect(coerceModelRows(scorer, [{ left_text: "First", right_text: "Second" }])).toEqual([{ left_text: "First", right_text: "Second" }]);
    expect(renderToStaticMarkup(<ModelServingWorkbench model={scorer} capacity={capacity} deployments={[deployment]} releases={[]} onChanged={vi.fn()} />)).toContain("Row 1: left_text");
  });
});

it("explains M3 startup before use and names the actual deployment stage", () => {
  const markup = renderToStaticMarkup(
    <ModelServingWorkbench
      model={model}
      capacity={{
        ...capacity,
        profiles: capacity.profiles.map((profile) => ({
          ...profile,
          runtime_kind: "lodge_m3_resolver",
        })),
      }}
      deployments={[
        {
          ...deployment,
          status: "provisioning",
          phase: "publishing_serving_artifacts",
        },
      ]}
      releases={[]}
      onChanged={vi.fn()}
    />,
  );
  expect(markup).toContain("around 10 minutes");
  expect(markup).toContain("Preparing model files");
  expect(markup).not.toContain("publishing_serving_artifacts");
  expect(markup).not.toContain("100%");
});

it("describes ready as available on demand rather than claiming a warm model", () => {
  const markup = renderToStaticMarkup(
    <ModelServingWorkbench
      model={model}
      capacity={capacity}
      deployments={[deployment]}
      releases={[]}
      onChanged={vi.fn()}
    />,
  );
  expect(markup).toContain("Available on demand");
  expect(markup).toContain("Starts again after idle");
  expect(markup).not.toContain("around 10 minutes");
});
