/**
 * Public error type. Thrown for any non-2xx response from the
 * Lodge API. Callers `instanceof ApiError` to distinguish HTTP
 * failures from network / programmer errors.
 *
 * `status` is the HTTP status and `code` is the server's machine-readable
 * error code when the response carries one (`detail.code`, for example
 * `summary_projection_warming`), so callers branch on them rather than on
 * message text. `retryAfterMs` is the server's retry hint (the Retry-After
 * header, else `detail.retry_after_seconds`) when it sent one.
 *
 * The `body` field carries whatever the server returned --
 * usually a `{detail: string}` object for FastAPI-style errors,
 * sometimes structured (e.g. onboarding's per-step report,
 * drift bucket entries). Consumers narrow with their own
 * type guards.
 */
export class ApiError extends Error {
  readonly status: number;
  readonly body: unknown;
  readonly code: string | undefined;
  readonly retryAfterMs: number | undefined;

  constructor(
    status: number,
    message: string,
    body: unknown,
    retryAfterHeader?: string | null,
  ) {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.body = body;
    const detail = (body as { detail?: unknown } | null)?.detail;
    const structured =
      detail && typeof detail === "object"
        ? (detail as { code?: unknown; retry_after_seconds?: unknown })
        : undefined;
    this.code = typeof structured?.code === "string" ? structured.code : undefined;
    const header = retryAfterHeader ? Number(retryAfterHeader) : NaN;
    const seconds = Number.isFinite(header)
      ? header
      : typeof structured?.retry_after_seconds === "number"
        ? structured.retry_after_seconds
        : undefined;
    this.retryAfterMs =
      seconds !== undefined && seconds >= 0 ? Math.round(seconds * 1000) : undefined;
  }
}
