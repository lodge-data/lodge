import type { ModelComputeCapacity } from "./api";

export const MODEL_COMPUTE_ADMIN_PATH = "/admin/model-compute";

export type ModelComputeGap =
  /** No compute policy covers the project. */
  | "not_set_up"
  /** A video model, and no GPU group is available to the project. */
  | "no_gpu_group"
  /** A video model whose GPU groups have no machine online: runs wait in the queue. */
  | "no_gpu_online"
  /** Compute exists, but none of it can run this kind of model. */
  | "no_matching_compute";

/** Why runs for this project (or this model) cannot start now, or null when they can. */
export function modelComputeGap({
  capacity,
  videoModel,
  canRun,
}: {
  capacity: ModelComputeCapacity | null;
  /** Null when no model is selected: only project-wide gaps apply. */
  videoModel: boolean | null;
  canRun: boolean;
}): ModelComputeGap | null {
  // GPU machines run video models only, so a missing policy is only self-serve for them.
  if (capacity === null) return videoModel === false ? "no_matching_compute" : "not_set_up";
  if (videoModel === null) return null;
  if (videoModel) {
    const gpuGroups = capacity.profiles.filter((profile) => profile.provider === "self_hosted");
    if (gpuGroups.length === 0) return "no_gpu_group";
    if (gpuGroups.every((profile) => !profile.runners_online)) return "no_gpu_online";
    return null;
  }
  return canRun ? null : "no_matching_compute";
}
