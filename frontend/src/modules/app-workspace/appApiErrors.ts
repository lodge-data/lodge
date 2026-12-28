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

/** Waits before each repeat of a request whose connection was cut. Together
 *  they outlast a web server restart or a release switching over. */
export const DROPPED_REQUEST_DELAYS_MS = [300, 1_000, 2_500];

/** The request never got an answer from Lodge: the connection was cut, or the
 *  web server had no API to pass it to. It says nothing about the request. */
export function isDroppedRequest(error: unknown): boolean {
  // Every browser reports a cut fetch as a TypeError, each in its own words.
  if (error instanceof TypeError)
    return /failed to fetch|load failed|networkerror|network connection/i.test(
      error.message,
    );
  const status =
    error instanceof AppApiFailureError
      ? error.status
      : apiFailure(error)?.status;
  return status === 502;
}

function abortableWait(ms: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    const stop = () => {
      clearTimeout(timer);
      reject(signal.reason);
    };
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", stop);
      resolve();
    }, ms);
    if (signal.aborted) stop();
    else signal.addEventListener("abort", stop, { once: true });
  });
}

/** Repeats a request that is safe to repeat while its connection is cut. */
export async function repeatDropped<T>(
  send: () => Promise<T>,
  signal: AbortSignal,
): Promise<T> {
  for (const delay of DROPPED_REQUEST_DELAYS_MS) {
    try {
      return await send();
    } catch (error) {
      if (signal.aborted || !isDroppedRequest(error)) throw error;
    }
    await abortableWait(delay, signal);
  }
  return send();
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
