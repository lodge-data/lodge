import { apiFetch, ApiRequestError } from "@/api/client";

export interface ModelInferenceStatus {
  request_id: string;
  deployment_id: string;
  model_version_id: string;
  input_sha256: string;
  status: string;
  phase: "awaiting_runner" | "running_local" | "running_azure" | "succeeded" | "failed" | "cancelled";
  route: string | null;
  fallback_reason: string | null;
  runner_name: string | null;
  row_count: number;
  cancel_requested: boolean;
  error_code: string | null;
  error_message: string | null;
}

export async function inferenceStatusByKey(deploymentId: string, key: string, signal: AbortSignal) {
  try {
    return await apiFetch<ModelInferenceStatus>(
      `/model-deployments/${deploymentId}/inference-requests/by-key/${encodeURIComponent(key)}`,
      { signal },
    );
  } catch (error) {
    if (error instanceof ApiRequestError && error.status === 404) return null;
    throw error;
  }
}

export function cancelInferenceRequest(requestId: string) {
  return apiFetch<ModelInferenceStatus>(`/model-inference-requests/${requestId}/cancel`, { method: "POST" });
}
