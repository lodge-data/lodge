import { ApiRequestError, apiFetch } from "@/api/client";
import { apiErrorCode } from "@/api/response";
import { abortableWait } from "@/lib/abortableWait";
import { defineText } from "@/lib/i18n";

import type { ModelVersion } from "./api";

/**
 * Registering, starting or building a model bundle copies and checks the whole bundle, which
 * can take minutes for one of a few gigabytes, so the server queues it as a job. The request
 * answers 202 with the job; the client polls it until it ends.
 */
export interface ModelBundleJob {
  id: string;
  model_id: string;
  operation: "register_file" | "start_source" | "build_source";
  status: "queued" | "running" | "stalled" | "succeeded" | "failed" | "cancelled";
  phase: string;
  bytes_done: number;
  bytes_total: number | null;
  cancel_requested: boolean;
  /** Why a failed job was refused, with the status the request would have answered. */
  error: { code: string; message: string; status: number } | null;
  /** The version a registration or build created. */
  model_version: ModelVersion | null;
  /** The draft revision a start wrote. */
  source_revision: number | null;
  created_at: string;
  completed_at: string | null;
}

/** Polls start every second and slow to every five, since a large bundle can take an hour. */
const FIRST_POLL_MS = 1000;
const MAX_POLL_MS = 5000;
/** Consecutive failed polls tolerated before giving up on a job that is still running. */
const MAX_POLL_ERRORS = 5;

/** How far a job has got, 0 to 100; 0 until it knows how many bytes it will read. */
export function bundleJobPercent(job: ModelBundleJob): number {
  if (!job.bytes_total) return job.status === "succeeded" ? 100 : 0;
  return Math.min(100, Math.round((job.bytes_done / job.bytes_total) * 100));
}

function bundleJobUrl(modelId: string, jobId: string): string {
  return `/models/${modelId}/bundle-jobs/${jobId}`;
}

/** The refusal of a failed or cancelled job, shaped like the request's own error used to be. */
function jobRefusal(job: ModelBundleJob): ApiRequestError {
  if (job.status === "failed" && job.error) {
    return new ApiRequestError({
      status: job.error.status,
      message: job.error.message,
      detail: job.error.message,
      rawDetail: { code: job.error.code, message: job.error.message },
    });
  }
  return new ApiRequestError({
    status: 409,
    message: defineText("The model bundle job was cancelled before it finished"),
    rawDetail: { code: "bundle_job_cancelled" },
  });
}

/**
 * Poll a queued job until it ends. Resolves with the succeeded job and throws an
 * ``ApiRequestError`` carrying the job's refusal when it fails or is cancelled.
 */
export async function awaitBundleJob(
  queued: ModelBundleJob,
  onUpdate?: (job: ModelBundleJob) => void,
  signal?: AbortSignal,
): Promise<ModelBundleJob> {
  let job = queued;
  let pollErrors = 0;
  let interval = FIRST_POLL_MS;
  onUpdate?.(job);
  while (job.status !== "succeeded") {
    if (job.status === "failed" || job.status === "cancelled") throw jobRefusal(job);
    await abortableWait(interval, signal);
    interval = Math.min(MAX_POLL_MS, interval + 500);
    try {
      job = await apiFetch<ModelBundleJob>(bundleJobUrl(job.model_id, job.id), { signal });
      pollErrors = 0;
    } catch (error) {
      if (signal?.aborted) throw signal.reason;
      pollErrors += 1;
      if (pollErrors >= MAX_POLL_ERRORS) throw error;
      continue;
    }
    onUpdate?.(job);
  }
  return job;
}

/** True for the refusal ``awaitBundleJob`` throws when someone stopped the job. */
export function isBundleJobCancelled(error: unknown): boolean {
  return apiErrorCode(error) === "bundle_job_cancelled";
}

/** The version a succeeded registration or build created. */
export function jobVersion(job: ModelBundleJob): ModelVersion {
  if (!job.model_version) {
    throw new ApiRequestError({
      status: 404,
      message: defineText("The version this job created is no longer available"),
    });
  }
  return job.model_version;
}

export function cancelBundleJob(job: ModelBundleJob): Promise<ModelBundleJob> {
  return apiFetch<ModelBundleJob>(`${bundleJobUrl(job.model_id, job.id)}/cancel`, {
    method: "POST",
  });
}
