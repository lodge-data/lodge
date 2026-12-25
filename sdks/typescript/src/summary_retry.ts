/**
 * Transparent retry of a summary read the server answered with a retryable
 * refusal, so an app never has to handle "warming" itself.
 *
 * A cohort summary projection's first build can outlast the server's own
 * bounded wait; the server then answers 503 with `detail.code`
 * `summary_projection_warming` and a retry hint. The same shape covers a
 * busy summary lane (503 with Retry-After) and a rate limit (429). The error
 * is read structurally -- `status`, `code`, `retryAfterMs` -- because it
 * arrives either as the HTTP client's `ApiError` or, through the App
 * Workspace host bridge, as a plain Error carrying the same fields.
 */
export interface SummaryRetryPolicy {
  /** Total time spent retrying one read before its error is thrown. */
  budgetMs: number;
  /** First backoff when the server sent no hint; doubles up to maxDelayMs. */
  initialDelayMs: number;
  maxDelayMs: number;
  sleep: (ms: number) => Promise<void>;
  now: () => number;
}

export const DEFAULT_SUMMARY_RETRY: SummaryRetryPolicy = {
  budgetMs: 120_000,
  initialDelayMs: 1_000,
  maxDelayMs: 10_000,
  sleep: (ms) => new Promise((resolve) => setTimeout(resolve, ms)),
  now: () => Date.now(),
};

interface RetryHints {
  status?: unknown;
  code?: unknown;
  retryAfterMs?: unknown;
  details?: unknown;
  body?: unknown;
}

function retryDetail(error: RetryHints): Record<string, unknown> {
  const fromBody = (error.body as { detail?: unknown } | null | undefined)?.detail;
  for (const candidate of [error.details, fromBody]) {
    if (candidate && typeof candidate === "object") {
      return candidate as Record<string, unknown>;
    }
  }
  return {};
}

export function isRetryableSummaryError(error: unknown): boolean {
  if (!error || typeof error !== "object") return false;
  const hints = error as RetryHints;
  const { status } = hints;
  if ((hints.code ?? retryDetail(hints).code) === "summary_projection_unavailable") return false;
  return status === 503 || status === 429 || status === 502 || status === 504;
}

/** The server's retry hint in milliseconds, from either error shape. */
export function summaryRetryAfterMs(error: unknown): number | undefined {
  const hints = error as RetryHints;
  if (typeof hints.retryAfterMs === "number") return hints.retryAfterMs;
  const seconds = retryDetail(hints).retry_after_seconds;
  return typeof seconds === "number" && seconds >= 0
    ? Math.round(seconds * 1000)
    : undefined;
}

export async function retrySummaryRead<T>(
  read: () => Promise<T>,
  policy: SummaryRetryPolicy = DEFAULT_SUMMARY_RETRY,
): Promise<T> {
  const started = policy.now();
  let backoff = policy.initialDelayMs;
  for (;;) {
    try {
      return await read();
    } catch (error) {
      if (!isRetryableSummaryError(error)) throw error;
      const delay = Math.min(
        Math.max(summaryRetryAfterMs(error) ?? backoff, 0),
        policy.maxDelayMs,
      );
      if (policy.now() - started + delay > policy.budgetMs) throw error;
      await policy.sleep(delay);
      backoff = Math.min(backoff * 2, policy.maxDelayMs);
    }
  }
}
