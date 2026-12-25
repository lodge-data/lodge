import { apiFetch } from "@/api/client";

export interface StandardModelPublication {
  id: string;
  name: string;
  role: "entity_extractor" | "entity_encoder" | "resolution_scorer";
  available: boolean;
  unavailable_reason: string | null;
  permitted_serving_profile_ids: string[];
}

export function fetchStandardModels(projectId: string): Promise<StandardModelPublication[]> {
  return apiFetch(`/projects/${projectId}/model-publications`);
}

export function bindStandardModel(
  projectId: string,
  publicationId: string,
  profileId: string,
): Promise<{ model_id: string }> {
  return apiFetch(`/projects/${projectId}/model-publications/${publicationId}/bindings`, {
    method: "POST",
    body: JSON.stringify({ serving_profile_id: profileId }),
  });
}
