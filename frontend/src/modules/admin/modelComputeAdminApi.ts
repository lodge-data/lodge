import { apiFetch } from "@/api/client";

export interface ModelRunnerRow {
  id: string;
  name: string;
  labels: string[];
  token_prefix: string;
  enabled: boolean;
  online: boolean;
  last_seen_at: string | null;
  last_seen_version: string | null;
  created_at: string;
  disabled_at: string | null;
}

export interface IssuedModelRunner extends ModelRunnerRow {
  token: string;
}

export interface ComputeProfileRow {
  id: string;
  name: string;
  display_name: string;
  provider: "azure_ml_serverless" | "self_hosted";
  region: string;
  instance_type: string;
  gpu_count_per_instance: number;
  max_runtime_seconds: number;
  hourly_rate_microusd: number;
  environment_id: string;
  runner_label: string | null;
  enabled: boolean;
}

export interface ComputePolicyRow {
  id: string;
  project_id: string | null;
  monthly_budget_microusd: number;
  per_run_limit_microusd: number;
  max_concurrent_runs: number;
  max_concurrent_gpu_runs: number;
  allowed_profile_ids: string[];
  allowed_regions: string[];
}

const BASE = "/admin/model-compute";

/** Administration calls act on one tenant; a system admin names it with X-Tenant-Id. */
function tenantFetch<T>(tenantId: string, path: string, init: RequestInit = {}): Promise<T> {
  const headers = new Headers(init.headers);
  if (tenantId) headers.set("X-Tenant-Id", tenantId);
  return apiFetch<T>(`${BASE}${path}`, { ...init, headers });
}

export const listRunners = (tenantId: string, signal?: AbortSignal) =>
  tenantFetch<ModelRunnerRow[]>(tenantId, "/runners", { signal });

export const disableRunner = (tenantId: string, id: string) =>
  tenantFetch<ModelRunnerRow>(tenantId, `/runners/${id}/disable`, { method: "POST" });

export const rotateRunnerToken = (tenantId: string, id: string) =>
  tenantFetch<IssuedModelRunner>(tenantId, `/runners/${id}/rotate-token`, { method: "POST" });

export const listComputeProfiles = (tenantId: string) =>
  tenantFetch<ComputeProfileRow[]>(tenantId, "/profiles?include_disabled=true");

export const listComputePolicies = (tenantId: string) =>
  tenantFetch<ComputePolicyRow[]>(tenantId, "/policies");

export function enableStandardModels(tenantId: string): Promise<unknown> {
  return apiFetch("/admin/model-serving/standard-models", {
    method: "POST",
    headers: { "X-Tenant-Id": tenantId },
  });
}

export interface ConnectMachineRequest {
  runnerName: string;
  /** Join this existing GPU group, or create `newGroup`. */
  profileId: string | null;
  newGroup: {
    displayName: string;
    label: string;
    hourlyRateMicrousd: number;
    maxRuntimeSeconds: number;
    gpus: number;
  } | null;
  /** Required only when the tenant has no compute budget yet. */
  budget: { monthlyMicrousd: number; perRunMicrousd: number } | null;
}

export interface ConnectedMachine {
  runner: IssuedModelRunner;
  profile: ComputeProfileRow;
  policies_updated: number;
}

/** Registers the runner, creates or joins its GPU group, and lets every project use the group, in one transaction. */
export function connectMachine(
  tenantId: string,
  request: ConnectMachineRequest,
): Promise<ConnectedMachine> {
  const group = request.newGroup;
  return tenantFetch<ConnectedMachine>(tenantId, "/runners/connect-machine", {
    method: "POST",
    body: JSON.stringify({
      runner_name: request.runnerName,
      profile_id: request.profileId,
      new_group: group
        ? {
            display_name: group.displayName,
            label: group.label,
            hourly_rate_microusd: group.hourlyRateMicrousd,
            max_runtime_seconds: group.maxRuntimeSeconds,
            gpu_count_per_instance: group.gpus,
          }
        : null,
      budget: request.budget
        ? {
            monthly_budget_microusd: request.budget.monthlyMicrousd,
            per_run_limit_microusd: request.budget.perRunMicrousd,
          }
        : null,
    }),
  });
}

export interface TenantBudget {
  monthlyMicrousd: number;
  perRunMicrousd: number;
  maxConcurrentRuns: number;
  maxConcurrentGpuRuns: number;
}

/** Changes the tenant-wide budget and limits; which profiles it allows is kept as is. */
export function updateTenantBudget(
  tenantId: string,
  policy: ComputePolicyRow,
  budget: TenantBudget,
): Promise<ComputePolicyRow> {
  return tenantFetch<ComputePolicyRow>(tenantId, "/policies", {
    method: "PUT",
    body: JSON.stringify({
      project_id: null,
      monthly_budget_microusd: budget.monthlyMicrousd,
      per_run_limit_microusd: budget.perRunMicrousd,
      max_concurrent_runs: budget.maxConcurrentRuns,
      max_concurrent_gpu_runs: budget.maxConcurrentGpuRuns,
      allowed_profile_ids: policy.allowed_profile_ids,
      allowed_regions: policy.allowed_regions,
    }),
  });
}

/** The one command that installs (or upgrades, or re-tokens) the runner on a Linux machine.
 * The installer asks for the token on the terminal, so the token never appears here. */
export function runnerInstallCommand(origin: string, labels: readonly string[]): string {
  return [
    `curl -fsSL ${origin}/api/model-runners/install.sh | sudo bash -s --`,
    `--url ${origin}`,
    ...labels.map((label) => `--label ${label}`),
  ].join(" \\\n  ");
}

/** A runner or label name derived from what a person typed. */
export function runnerSlug(value: string): string {
  return value
    .toLowerCase()
    .replace(/[^a-z0-9_.-]+/g, "-")
    .replace(/^[-_.]+|-+$/g, "")
    .slice(0, 64);
}

const NAME_PATTERN = /^[a-z0-9][a-z0-9_.-]{0,63}$/;

export function validRunnerName(value: string): boolean {
  return NAME_PATTERN.test(value);
}

/** The runner label a self-hosted profile sends work to. */
export function profileRunnerLabel(row: ComputeProfileRow): string {
  return row.runner_label ?? "";
}
