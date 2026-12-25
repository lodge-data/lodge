import type { ModelAsset } from "./api";

function policySection(
  model: ModelAsset,
  key: string,
): Record<string, unknown> {
  const value = model.release_policy[key];
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

export function lodgeModelRole(model: ModelAsset): string | null {
  const resolution = policySection(model, "resolution_scorer");
  const encoder = policySection(model, "entity_encoder");
  const extractor = policySection(model, "entity_extractor");
  if (resolution.default === true) {
    return "Default resolution model";
  }
  if (encoder.default === true) {
    return "Default entity embedding model";
  }
  if (resolution.enabled === true) return "Resolution model";
  if (encoder.enabled === true) return "Entity embedding model";
  if (extractor.enabled === true) return "Extraction model";
  return null;
}

export function modelUseCase(model: ModelAsset): string {
  const role = lodgeModelRole(model);
  if (role?.toLowerCase().includes("resolution")) return "Entity resolution";
  if (role?.toLowerCase().includes("embedding")) return "Candidate discovery";
  if (role?.toLowerCase().includes("extraction")) return "Extract information";
  if (model.task_type === "video_events") return "Find events in video";
  return model.task_type === "regression"
    ? `Predict ${model.target_column}`
    : `Classify ${model.target_column}`;
}

export function modelPortfolioGroup(
  model: ModelAsset,
): "Lodge defaults" | "Project models" {
  return lodgeModelRole(model)?.startsWith("Default")
    ? "Lodge defaults"
    : "Project models";
}

export function isManagedModel(model: ModelAsset): boolean {
  return model.training_spec.kind === "lodge_managed_import";
}
