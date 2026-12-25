import { apiFetch } from "@/api/client";
import type {
  AppIdeSession,
  AppIdeSessionStatus,
} from "@/modules/app-workspace/types";
import type { ModelSource } from "./modelSourceApi";

const root = (modelId: string) => `/models/${modelId}/ide-sessions`;

export function createModelIdeSession(modelId: string, revision: number) {
  return apiFetch<AppIdeSession>(root(modelId), {
    method: "POST",
    body: JSON.stringify({ expected_revision: revision }),
  });
}

export function readModelIdeSession(
  modelId: string,
  sessionId: string,
  signal: AbortSignal,
) {
  return apiFetch<AppIdeSessionStatus>(`${root(modelId)}/${sessionId}`, {
    signal,
  });
}

export function saveModelIdeSession(modelId: string, sessionId: string) {
  return apiFetch<ModelSource>(`${root(modelId)}/${sessionId}/save`, {
    method: "POST",
  });
}

export function closeModelIdeSession(modelId: string, sessionId: string) {
  return apiFetch<void>(`${root(modelId)}/${sessionId}`, { method: "DELETE" });
}
