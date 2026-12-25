import { apiFetch } from "@/api/client";

export interface ModelRuntimeOption {
  id: string;
  workload: "job" | "online_inference";
  display_name: string;
  provider: string;
  region: string;
  hardware_name: string;
  accelerator_name: string | null;
  accelerator_count: number;
  accelerator_memory_mib: number;
  cpu_cores: number;
  memory_mib: number | null;
  pricing_unit: "instance_hour" | "active_replica_hour";
  estimated_hourly_rate_microusd: number | null;
  rate_source: string | null;
  rate_updated_at: string | null;
  availability: "available" | "checked_at_launch";
  availability_detail: string;
  compatible: boolean;
  compatibility_detail: string;
  default_scope: "model" | "project" | "tenant" | null;
}

export interface ModelRuntimeCatalog {
  defaults: {
    compute_profile_id: string | null;
    compute_scope: "model" | "project" | "tenant" | null;
    serving_profile_id: string | null;
    serving_scope: "model" | "project" | "tenant" | null;
  };
  runtimes: ModelRuntimeOption[];
}

export function fetchModelRuntimeCatalog(
  modelId: string,
): Promise<ModelRuntimeCatalog> {
  return apiFetch<ModelRuntimeCatalog>(`/models/${modelId}/runtimes`);
}

export function updateModelRuntimeDefaults(
  projectId: string,
  body: {
    model_id?: string;
    compute_profile_id?: string;
    serving_profile_id?: string;
  },
): Promise<ModelRuntimeCatalog["defaults"]> {
  return apiFetch<ModelRuntimeCatalog["defaults"]>(
    `/projects/${projectId}/model-runtime-defaults`,
    { method: "PUT", body: JSON.stringify(body) },
  );
}
