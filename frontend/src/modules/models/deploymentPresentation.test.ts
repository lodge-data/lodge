import { describe, expect, it } from "vitest";

import type { ModelDeployment, ModelServingProfile } from "./api";
import {
  deploymentCost,
  deploymentHardware,
  requestCostCeiling,
} from "./deploymentPresentation";

const profile: ModelServingProfile = {
  id: "profile-m3",
  name: "lodge-m3-resolver-t4",
  display_name: "Lodge M3 resolver · Azure T4",
  provider: "azure_container_apps",
  region: "eastus",
  runtime_kind: "lodge_m3_resolver",
  workload_profile_name: "gpu-t4",
  cpu_millicores: 8000,
  memory_mib: 57344,
  accelerator_name: "NVIDIA T4",
  accelerator_count: 1,
  accelerator_memory_mib: 16384,
  gpu_rate_microusd_per_second: 639,
  rate_source: "azure_public_payg_estimate",
  rate_updated_at: "2026-08-29T00:00:00Z",
  max_replicas: 1,
  concurrent_requests: 8,
  request_timeout_seconds: 300,
  max_request_rows: 100_000,
  max_request_bytes: 104_857_600,
  request_cost_ceiling_microusd: 0,
};

const deployment: ModelDeployment = {
  id: "deployment-1",
  model_id: "model-1",
  model_version_id: "version-1",
  model_release_id: "release-1",
  project_id: "project-1",
  serving_profile_id: profile.id,
  channel: "production",
  status: "ready",
  phase: "ready_scale_to_zero",
  progress: {},
  provider: "azure_container_apps",
  region: "eastus",
  min_replicas: 0,
  max_replicas: 1,
  accrued_cost_microusd: 0,
  actual_cost_microusd: null,
  cost_currency: "USD",
  cost_reconciliation_status: "pending",
  cancel_requested_at: null,
  provisioned_at: "2026-08-29T00:00:00Z",
  stopped_at: null,
  terminal_error_code: null,
  terminal_error_message: null,
  created_at: "2026-08-29T00:00:00Z",
  updated_at: "2026-08-29T00:00:00Z",
};

describe("deployment presentation", () => {
  it("shows the admitted GPU workload and resources", () => {
    expect(deploymentHardware(deployment, [profile])).toEqual({
      primary: "Lodge M3 resolver · Azure T4",
      secondary: "gpu-t4 · 8 vCPU · 56 GiB",
    });
  });

  it("does not present a zero internal estimate as zero billed cost", () => {
    expect(deploymentCost(deployment)).toEqual({
      primary: "Estimate unavailable",
      secondary: "Billed after deployment stops",
    });
    expect(
      deploymentCost({
        ...deployment,
        status: "stopped",
        stopped_at: "2026-08-29T01:00:00Z",
      }),
    ).toEqual({ primary: "Pending", secondary: "Azure reconciliation" });
  });

  it("labels an Azure-reconciled zero as billed", () => {
    expect(
      deploymentCost({
        ...deployment,
        status: "stopped",
        actual_cost_microusd: 0,
        cost_reconciliation_status: "reconciled",
      }),
    ).toEqual({ primary: "$0.00", secondary: "Azure billed" });
  });

  it("does not present an unset request estimate as free inference", () => {
    expect(requestCostCeiling(profile)).toBe("Not estimated");
  });
});
