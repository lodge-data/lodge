import { apiFetch } from "@/api/client";
import { libraryFolderHeaders } from "@/api/libraryFolder";
import { uploadProjectFile } from "@/modules/workspace/fileUploadRouting";

import type { ModelAsset, ModelRun, ModelRunKind, ModelVersion } from "./api";
import { awaitBundleJob, jobVersion, type ModelBundleJob } from "./bundleJobs";

export const BUNDLE_ACCEPT = ".tar.gz,.tgz,.zip";

/** A project video a video events model can run on. */
export interface ProjectVideo {
  id: string;
  name: string;
  content_type: string;
  size_bytes: number;
  duration_seconds: number | null;
}

export function fetchProjectVideos(projectId: string): Promise<ProjectVideo[]> {
  return apiFetch<ProjectVideo[]>(`/projects/${projectId}/videos`);
}

export function createVideoModel(
  projectId: string,
  body: { name: string; description?: string },
  folderId?: string,
): Promise<ModelAsset> {
  return apiFetch<ModelAsset>(`/projects/${projectId}/models`, {
    method: "POST",
    body: JSON.stringify({ ...body, task_type: "video_events" }),
    headers: libraryFolderHeaders(folderId),
  });
}

/** Register a project file's bundle as a candidate version; resolves when the job has recorded it. */
export async function registerBundleVersion(
  modelId: string,
  fileId: string,
  onJob?: (job: ModelBundleJob) => void,
): Promise<ModelVersion> {
  const queued = await apiFetch<ModelBundleJob>(`/models/${modelId}/versions/from-file`, {
    method: "POST",
    body: JSON.stringify({ file_id: fileId }),
  });
  return jobVersion(await awaitBundleJob(queued, onJob));
}

/** Where an upload stands: sending the file, then the job that checks and stores it. */
export type BundleProgress =
  | { stage: "upload"; percent: number }
  | { stage: "register"; job: ModelBundleJob };

/** Upload a code bundle as a project file, then register it as a candidate version. */
export async function uploadBundleVersion(
  projectId: string,
  modelId: string,
  file: File,
  onProgress?: (progress: BundleProgress) => void,
  folderId?: string,
): Promise<ModelVersion> {
  const uploaded = await uploadProjectFile(
    projectId,
    file,
    (sent) =>
      onProgress?.({
        stage: "upload",
        percent: Math.round((sent / Math.max(1, file.size)) * 100),
      }),
    folderId,
  );
  return registerBundleVersion(modelId, uploaded.id, (job) =>
    onProgress?.({ stage: "register", job }),
  );
}

export function approveBundleVersion(
  modelId: string,
  versionId: string,
  note: string,
): Promise<ModelVersion> {
  return apiFetch<ModelVersion>(
    `/models/${modelId}/versions/${versionId}/approve`,
    { method: "POST", body: JSON.stringify({ note }) },
  );
}

/** The primary input role each run kind reads. */
export const MODEL_INPUT_ROLE: Record<ModelRunKind, "prediction" | "evaluation" | "train"> = {
  batch_predict: "prediction",
  evaluate: "evaluation",
  train: "train",
};

export function createVideoRun(
  modelId: string,
  body: {
    runKind?: ModelRunKind;
    computeProfileId: string;
    versionId: string;
    input: { kind: "video"; videoId: string } |
      { kind: "datatable"; tableId: string; transactionId: string };
    context: { tableId: string; transactionId: string } | null;
    maxRuntimeSeconds: number;
    /** Run the model's source at this revision laid over `versionId` (evaluate or train). */
    draftRevision?: number;
    parameters?: Record<string, unknown>;
  },
): Promise<ModelRun> {
  const runKind = body.runKind ?? "batch_predict";
  const inputs: Array<Record<string, string>> = [
    body.input.kind === "video"
      ? { role: MODEL_INPUT_ROLE[runKind], kind: "video", video_id: body.input.videoId }
      : { role: MODEL_INPUT_ROLE[runKind], kind: "datatable", table_id: body.input.tableId,
          transaction_id: body.input.transactionId },
  ];
  if (body.context) {
    inputs.push({
      role: "context",
      kind: "datatable",
      table_id: body.context.tableId,
      transaction_id: body.context.transactionId,
    });
  }
  return apiFetch<ModelRun>(`/models/${modelId}/runs`, {
    method: "POST",
    body: JSON.stringify({
      run_kind: runKind,
      compute_profile_id: body.computeProfileId,
      requested_instances: 1,
      max_runtime_seconds: body.maxRuntimeSeconds,
      source_model_version_id: body.versionId,
      source_draft_revision: body.draftRevision,
      inputs,
      parameters: body.parameters ?? {},
    }),
  });
}

/** What a version's bundle can be asked to do; versions from before evaluation only predict. */
export function versionRunKinds(version: ModelVersion): ModelRunKind[] {
  return version.input_schema?.run_kinds ?? ["batch_predict"];
}

/** Successful evaluations of the version itself (not of draft source) that can approve it. */
export function approvalEvaluations(runs: ModelRun[], version: ModelVersion): ModelRun[] {
  return runs.filter(
    (run) =>
      run.run_kind === "evaluate" &&
      run.status === "succeeded" &&
      run.source_draft_revision == null &&
      run.source_model_version_id === version.id,
  );
}

/** Approve a version on a successful evaluation run of it, with an optional note. */
export function approveVersionOnEvaluation(
  modelId: string,
  versionId: string,
  evaluationRunId: string,
  note: string,
): Promise<ModelVersion> {
  return apiFetch<ModelVersion>(
    `/models/${modelId}/versions/${versionId}/approve`,
    {
      method: "POST",
      body: JSON.stringify({
        evaluation_run_id: evaluationRunId,
        note: note.trim() || undefined,
      }),
    },
  );
}

/** A pipeline Predict step that runs a version of the model. */
export interface ModelPipelineStep {
  definition_id: string;
  definition_name: string;
  node_key: string;
  display_name: string | null;
  model_version_id: string;
  version: number;
}

/** The Predict steps, in pipelines the caller may manage, that run a version of this model. */
export function fetchModelPipelineSteps(modelId: string): Promise<ModelPipelineStep[]> {
  return apiFetch<ModelPipelineStep[]>(`/models/${modelId}/pipeline-steps`);
}

/** Point the named pipelines' Predict steps for this model at an approved version. */
export function switchVersionPipelines(
  modelId: string,
  versionId: string,
  definitionIds: string[],
): Promise<ModelPipelineStep[]> {
  return apiFetch<ModelPipelineStep[]>(`/models/${modelId}/versions/${versionId}/pipelines`, {
    method: "POST",
    body: JSON.stringify({ definition_ids: definitionIds }),
  });
}
