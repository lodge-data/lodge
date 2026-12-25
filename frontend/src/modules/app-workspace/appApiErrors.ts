import type { AppRpcError } from "./appPreviewProtocol";
import { UUID_PATTERN } from "./appRuntimeContext";

export class AppApiRequestError extends Error {}

interface ApiFailure {
  status: number;
  message: string;
  detail?: string;
  rawDetail?: unknown;
}

interface AppApiFailureOptions {
  code?: string;
  status?: number;
  details?: unknown;
  reportAsPreviewError?: boolean;
}

/** A structured server refusal that app code can handle without a crash. */
export class AppApiFailureError extends Error {
  readonly code: string | undefined;
  readonly status: number | undefined;
  readonly details: unknown;
  readonly reportAsPreviewError: boolean;

  constructor(message: string, options: AppApiFailureOptions = {}) {
    super(message);
    this.name = "AppApiFailureError";
    this.code = options.code;
    this.status = options.status;
    this.details = options.details;
    this.reportAsPreviewError = options.reportAsPreviewError ?? true;
  }
}

function apiFailure(value: unknown): ApiFailure | null {
  if (!value || typeof value !== "object") return null;
  const candidate = value as Partial<ApiFailure>;
  if (
    typeof candidate.status !== "number" ||
    !Number.isInteger(candidate.status) ||
    typeof candidate.message !== "string"
  ) {
    return null;
  }
  return candidate as ApiFailure;
}

/**
 * The status and machine-readable code of a failed read, for the app to branch
 * on. App code used to receive a bare "App data request failed." with no way
 * to tell a retryable 503 from a 403, so it string-matched or never retried.
 *
 * The server's message is passed through only for the statuses a caller is
 * expected to wait out (429 and 5xx); a client error keeps the generic text.
 * `retry_after_seconds` rides in `details` so the SDK can honor it; nothing
 * else of the response body crosses the bridge.
 */
export function apiRequestRpcError(
  error: unknown,
  genericMessage: string,
): AppRpcError | null {
  const failure = apiFailure(error);
  if (!failure || failure.status === 0) return null;
  const raw =
    failure.rawDetail && typeof failure.rawDetail === "object"
      ? (failure.rawDetail as Record<string, unknown>)
      : null;
  const retryAfter = raw?.retry_after_seconds;
  const waitable = failure.status === 429 || failure.status >= 500;
  return {
    message: waitable ? (failure.detail ?? failure.message) : genericMessage,
    status: failure.status,
    ...(typeof raw?.code === "string" ? { code: raw.code } : {}),
    ...(typeof retryAfter === "number" && retryAfter >= 0
      ? { details: { retry_after_seconds: retryAfter } }
      : {}),
  };
}

/**
 * A refusal the SDK retries on its own (429, 503). It is not a preview error:
 * the app is still waiting, and the final failure reaches it as a thrown error.
 */
export function isTransientApiFailure(error: unknown): boolean {
  const status = apiFailure(error)?.status;
  return status === 429 || status === 503;
}

export function apiFailureRpcError(error: AppApiFailureError): AppRpcError {
  return {
    message: error.message,
    ...(error.code ? { code: error.code } : {}),
    ...(error.status !== undefined ? { status: error.status } : {}),
    ...(error.details !== undefined ? { details: error.details } : {}),
  };
}

export function appApiFailure(error: unknown): unknown {
  const failure = apiFailure(error);
  if (!failure) return error;
  const raw =
    failure.rawDetail && typeof failure.rawDetail === "object"
      ? (failure.rawDetail as Record<string, unknown>)
      : null;
  const rawExisting =
    raw?.existing_run && typeof raw.existing_run === "object"
      ? (raw.existing_run as Record<string, unknown>)
      : null;
  const existingRun =
    typeof rawExisting?.id === "string" &&
    UUID_PATTERN.test(rawExisting.id) &&
    typeof rawExisting.status === "string"
      ? { id: rawExisting.id, status: rawExisting.status }
      : null;
  const message =
    (typeof raw?.message === "string" ? raw.message : null) ??
    failure.detail ??
    failure.message;
  return new AppApiFailureError(message, {
    code: typeof raw?.code === "string" ? raw.code : "operation_request_failed",
    status: failure.status,
    details: existingRun
      ? { existingRun }
      : raw?.connection
        ? { connection: raw.connection }
        : undefined,
    reportAsPreviewError: failure.status === 0 || failure.status >= 500,
  });
}
