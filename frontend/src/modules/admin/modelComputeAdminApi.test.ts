import { afterEach, describe, expect, it, vi } from "vitest";

import * as client from "@/api/client";
import {
  connectMachine,
  runnerInstallCommand,
  runnerSlug,
  updateTenantBudget,
  validRunnerName,
  type ComputePolicyRow,
} from "./modelComputeAdminApi";

afterEach(() => vi.restoreAllMocks());

describe("runner helpers", () => {
  it("validates runner names", () => {
    expect(validRunnerName("gym-gpu.1")).toBe(true);
    expect(validRunnerName("Gym GPU")).toBe(false);
    expect(validRunnerName("-gpu")).toBe(false);
  });

  it("derives a valid name from what a person typed", () => {
    expect(runnerSlug("  Gym 5090 (main) ")).toBe("gym-5090-main");
    expect(validRunnerName(runnerSlug("Gym 5090 (main)"))).toBe(true);
    expect(runnerSlug("!!!")).toBe("");
  });

  it("builds an install command that never carries the token", () => {
    const command = runnerInstallCommand("https://app.example.com", ["gpu-5090", "cuda12"]);
    expect(command).toContain("curl -fsSL https://app.example.com/api/model-runners/install.sh | sudo bash -s --");
    expect(command).toContain("--url https://app.example.com");
    expect(command).toContain("--label gpu-5090");
    expect(command).toContain("--label cuda12");
    expect(command).not.toContain("lmr_");
    expect(command).not.toContain("--token");
  });
});

describe("connectMachine", () => {
  it("sends one request for a new group with the first budget", async () => {
    const fetch = vi.spyOn(client, "apiFetch").mockResolvedValue({});

    await connectMachine("tenant-1", {
      runnerName: "gym-5090",
      profileId: null,
      newGroup: { displayName: "Gym GPUs", label: "gym-gpus", hourlyRateMicrousd: 1_500_000, maxRuntimeSeconds: 14_400, gpus: 1 },
      budget: { monthlyMicrousd: 500_000_000, perRunMicrousd: 50_000_000 },
    });

    expect(fetch).toHaveBeenCalledTimes(1);
    expect(fetch.mock.calls[0][0]).toBe("/admin/model-compute/runners/connect-machine");
    expect((fetch.mock.calls[0][1]?.headers as Headers).get("X-Tenant-Id")).toBe("tenant-1");
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({
      runner_name: "gym-5090",
      profile_id: null,
      new_group: {
        display_name: "Gym GPUs",
        label: "gym-gpus",
        hourly_rate_microusd: 1_500_000,
        max_runtime_seconds: 14_400,
        gpu_count_per_instance: 1,
      },
      budget: { monthly_budget_microusd: 500_000_000, per_run_limit_microusd: 50_000_000 },
    });
  });

  it("joins an existing group without a budget", async () => {
    const fetch = vi.spyOn(client, "apiFetch").mockResolvedValue({});

    await connectMachine("tenant-1", { runnerName: "gym-b", profileId: "profile-1", newGroup: null, budget: null });

    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({
      runner_name: "gym-b",
      profile_id: "profile-1",
      new_group: null,
      budget: null,
    });
  });
});

describe("updateTenantBudget", () => {
  it("changes the limits and keeps the allowed profiles", async () => {
    const fetch = vi.spyOn(client, "apiFetch").mockResolvedValue({});
    const policy = {
      allowed_profile_ids: ["azure-1", "gpu-1"],
      allowed_regions: ["eastus", "self-hosted"],
    } as ComputePolicyRow;

    await updateTenantBudget("tenant-1", policy, {
      monthlyMicrousd: 900,
      perRunMicrousd: 90,
      maxConcurrentRuns: 3,
      maxConcurrentGpuRuns: 2,
    });

    expect(fetch.mock.calls[0][0]).toBe("/admin/model-compute/policies");
    expect(JSON.parse(String(fetch.mock.calls[0][1]?.body))).toEqual({
      project_id: null,
      monthly_budget_microusd: 900,
      per_run_limit_microusd: 90,
      max_concurrent_runs: 3,
      max_concurrent_gpu_runs: 2,
      allowed_profile_ids: ["azure-1", "gpu-1"],
      allowed_regions: ["eastus", "self-hosted"],
    });
  });
});
