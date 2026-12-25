import { ApiRequestError, apiFetch, apiFetchStream } from "@/api/client";
import { defineText } from "@/lib/i18n";

import type { ModelRunKind, ModelVersion } from "./api";
import { awaitBundleJob, jobVersion, type ModelBundleJob } from "./bundleJobs";

/** A model's editable source: the text files plus the base-bundle files the editor cannot hold. */
export interface ModelSource {
  /** 0 means no draft has been started. */
  revision: number;
  base_version_id: string | null;
  files: Record<string, string>;
  locked_entries: Array<{ path: string; size_bytes: number }>;
}

const root = (modelId: string) => `/models/${modelId}/source`;
const filePath = (path: string) =>
  path.split("/").map(encodeURIComponent).join("/");

export function fetchModelSource(modelId: string, signal?: AbortSignal): Promise<ModelSource> {
  return apiFetch<ModelSource>(root(modelId), { signal });
}

export function saveSourceFile(
  modelId: string,
  path: string,
  content: string,
  expectedRevision: number,
): Promise<ModelSource> {
  return apiFetch<ModelSource>(`${root(modelId)}/files/${filePath(path)}`, {
    method: "PUT",
    body: JSON.stringify({ content, expected_revision: expectedRevision }),
  });
}

export function deleteSourceFile(
  modelId: string,
  path: string,
  expectedRevision: number,
): Promise<ModelSource> {
  return apiFetch<ModelSource>(
    `${root(modelId)}/files/${filePath(path)}?expected_revision=${expectedRevision}`,
    { method: "DELETE" },
  );
}

/** Start the draft from a version or the template; resolves with the started source. */
export async function startModelSource(
  modelId: string,
  origin: { versionId: string } | { template: true },
  expectedRevision: number,
  onJob?: (job: ModelBundleJob) => void,
): Promise<ModelSource> {
  const queued = await apiFetch<ModelBundleJob>(`${root(modelId)}/start`, {
    method: "POST",
    body: JSON.stringify({
      expected_revision: expectedRevision,
      ...("versionId" in origin
        ? { version_id: origin.versionId }
        : { template: true }),
    }),
  });
  await awaitBundleJob(queued, onJob);
  return fetchModelSource(modelId);
}

/** Build the saved draft into the next candidate version; resolves when it is recorded. */
export async function buildModelSource(
  modelId: string,
  expectedRevision: number,
  onJob?: (job: ModelBundleJob) => void,
): Promise<ModelVersion> {
  const queued = await apiFetch<ModelBundleJob>(`${root(modelId)}/build`, {
    method: "POST",
    body: JSON.stringify({ expected_revision: expectedRevision }),
  });
  return jobVersion(await awaitBundleJob(queued, onJob));
}

/** What a run printed, as plain text; null when the run has no log. */
export async function fetchRunLog(runId: string): Promise<string | null> {
  const response = await apiFetchStream(`/model-runs/${runId}/log`);
  if (response.status === 404) return null;
  if (!response.ok) {
    throw new ApiRequestError({
      status: response.status,
      message: defineText("The run log could not be loaded"),
    });
  }
  return response.text();
}

/** The draft revision to replace when its base version's training inputs can no longer be verified. */
export function unverifiableBaseRevision(error: unknown): number | null {
  if (!(error instanceof ApiRequestError) || error.status !== 409) return null;
  const detail = error.rawDetail as { code?: string; revision?: number } | undefined;
  return detail?.code === "model_source_base_unverifiable" &&
    typeof detail.revision === "number"
    ? detail.revision
    : null;
}

/** True when `error` is the server refusing a change made against an outdated revision. */
export function isRevisionConflict(error: unknown): boolean {
  if (!(error instanceof ApiRequestError) || error.status !== 409) return false;
  return (error.rawDetail as { code?: string } | undefined)?.code === "source_revision_conflict";
}

/** The kinds of run a draft's own lodge-model.json offers besides predictions. */
export function draftRunKinds(manifestText: string | undefined): ModelRunKind[] {
  if (!manifestText) return [];
  try {
    const entrypoints = (JSON.parse(manifestText) as { entrypoints?: unknown })
      .entrypoints;
    if (!entrypoints || typeof entrypoints !== "object") return [];
    return (["evaluate", "train"] as const).filter((kind) => kind in entrypoints);
  } catch {
    return [];
  }
}
