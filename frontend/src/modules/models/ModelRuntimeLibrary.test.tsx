import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it, vi } from "vitest";

import type { ModelAsset } from "./api";
import type { ModelRuntimeCatalog } from "./runtimeApi";
import { ModelRuntimeLibrary } from "./ModelRuntimeLibrary";

const model: ModelAsset = {
  id: "model-1",
  project_id: "project-1",
  project_branch_id: null,
  name: "Lodge M3 Resolution",
  description: null,
  task_type: "classification",
  target_column: "resolution_outcome",
  entity_key_column: null,
  event_time_column: null,
  input_schema: { columns: [] },
  output_schema: { columns: [] },
  training_spec: {},
  release_policy: {},
  config_version: 1,
  created_at: "2026-08-29T00:00:00Z",
  updated_at: "2026-08-29T00:00:00Z",
};

const catalog: ModelRuntimeCatalog = {
  defaults: {
    compute_profile_id: null,
    compute_scope: null,
    serving_profile_id: "m3-t4",
    serving_scope: "model",
  },
  runtimes: [
    {
      id: "training-gpu",
      workload: "job",
      display_name: "Azure ML GPU job",
      provider: "azure_ml",
      region: "eastus",
      hardware_name: "Standard_NC4as_T4_v3",
      accelerator_name: "NVIDIA T4",
      accelerator_count: 1,
      accelerator_memory_mib: 16_384,
      cpu_cores: 4,
      memory_mib: null,
      pricing_unit: "instance_hour",
      estimated_hourly_rate_microusd: null,
      rate_source: null,
      rate_updated_at: null,
      availability: "checked_at_launch",
      availability_detail: "Azure capacity is checked before launch",
      compatible: true,
      compatibility_detail: "Compatible with this model",
      default_scope: null,
    },
    {
      id: "m3-t4",
      workload: "online_inference",
      display_name: "Lodge M3 resolver · Azure T4",
      provider: "azure_container_apps",
      region: "eastus",
      hardware_name: "gpu-t4",
      accelerator_name: "NVIDIA T4",
      accelerator_count: 1,
      accelerator_memory_mib: 16_384,
      cpu_cores: 8,
      memory_mib: 57_344,
      pricing_unit: "active_replica_hour",
      estimated_hourly_rate_microusd: 2_900_000,
      rate_source: "azure_public_payg_estimate",
      rate_updated_at: "2026-08-29T00:00:00Z",
      availability: "available",
      availability_detail: "Capacity is checked while provisioning",
      compatible: true,
      compatibility_detail: "Compatible with this model",
      default_scope: "model",
    },
  ],
};

describe("ModelRuntimeLibrary", () => {
  it("shows hardware, region, estimate source, and inherited default", () => {
    const markup = renderToStaticMarkup(
      <ModelRuntimeLibrary model={model} catalog={catalog} onSaved={vi.fn()} />,
    );

    expect(markup).toContain("Runtime library");
    expect(markup).toContain("NVIDIA T4");
    expect(markup).toContain("eastus");
    expect(markup).toContain("Azure public estimate");
    expect(markup).toContain("Rate unavailable");
    expect(markup).toContain("Checked at launch");
    expect(markup).toContain("Model · Default");
    expect(markup).not.toContain("$0.00");
  });
});
