/**
 * Conditional revalidation and server-directed retries for the HTTP client.
 *
 * - Revalidation: a response with an `ETag` is remembered (the
 *   `etagCacheSize` most recent, least recently used out). The next identical
 *   request sends `If-None-Match`, and a 304 is answered with the remembered
 *   body without a transfer. Public-app reads and entity pages answer 304
 *   whenever the data has not changed.
 * - Retry-After: a 429 that names a `Retry-After` was refused before any work
 *   ran (a rate limit, a full admission lane), so the identical request is
 *   retried after that wait plus jitter, a bounded number of times. A 503
 *   that names one is not always so clean: the server also answers 503 when a
 *   request ran out of its database budget, after it may have committed part
 *   of its work (an operation run created and then executing). So a 503 is
 *   retried only for a request that is safe to repeat (see `mayRetry`).
 *   Without the header (an exhausted allowance) nothing is retried: waiting
 *   would not clear it.
 * - Timeouts are never retried. A request the client stopped waiting for may
 *   still be running on the server.
 */

export interface RetryPolicy {
  /** Retries after the first attempt. */
  maxRetries: number;
  /** Longest single wait, whatever the server asked for. */
  maxDelayMs: number;
}

export const DEFAULT_RETRY_POLICY: RetryPolicy = {
  maxRetries: 3,
  maxDelayMs: 10_000,
};
export const DEFAULT_ETAG_CACHE_SIZE = 256;

/** Methods whose repeat changes nothing a first attempt did not. */
const IDEMPOTENT_METHODS: ReadonlySet<string> = new Set(["GET", "HEAD", "PUT"]);

/**
 * Whether a refusal with `status` may be retried for this request.
 *
 * 429 always: the server refuses with it only before doing any work. 503 only
 * when repeating the request is safe: an idempotent method, or a request the
 * caller marked `repeatable` (a POST that only reads, or a write sent with an
 * `Idempotency-Key` to a route that deduplicates by it). Any other POST, PATCH
 * or DELETE is never repeated, because the server may already have applied it.
 */
export function mayRetry(
  status: number,
  request: { method: string; repeatable?: boolean },
): boolean {
  if (status === 429) return true;
  if (status !== 503) return false;
  return (
    IDEMPOTENT_METHODS.has(request.method.toUpperCase()) ||
    request.repeatable === true
  );
}

/** Milliseconds before retry `attempt` (1-based), or null to stop. */
export function retryDelayMs(
  policy: RetryPolicy,
  retryAfter: string | null,
  attempt: number,
  random: () => number = Math.random,
): number | null {
  if (attempt > policy.maxRetries || retryAfter == null) return null;
  const seconds = Number(retryAfter);
  if (!Number.isFinite(seconds) || seconds < 0) return null;
  const base = seconds * 1000;
  // Jitter keeps many refused clients from returning in one burst.
  return Math.min(
    policy.maxDelayMs,
    base + random() * Math.max(base, 100) * 0.5,
  );
}

export interface CachedResponse {
  etag: string;
  status: number;
  body: ArrayBuffer;
  headers: [string, string][];
}

/** The most recent ETag-validated responses, keyed by request. */
export class ResponseCache {
  private readonly entries = new Map<string, CachedResponse>();
  private readonly capacity: number;

  constructor(capacity: number) {
    this.capacity = capacity;
  }

  get enabled(): boolean {
    return this.capacity > 0;
  }

  get(key: string): CachedResponse | undefined {
    const entry = this.entries.get(key);
    if (entry) {
      this.entries.delete(key);
      this.entries.set(key, entry);
    }
    return entry;
  }

  set(key: string, entry: CachedResponse): void {
    if (!this.enabled) return;
    this.entries.delete(key);
    this.entries.set(key, entry);
    while (this.entries.size > this.capacity) {
      const oldest = this.entries.keys().next().value;
      if (oldest === undefined) break;
      this.entries.delete(oldest);
    }
  }
}

/** A response rebuilt from a remembered one, for a 304. */
export function cachedToResponse(entry: CachedResponse): Response {
  return new Response(entry.body.slice(0), {
    status: entry.status,
    headers: entry.headers,
  });
}

export async function rememberResponse(
  response: Response,
): Promise<CachedResponse | null> {
  const etag = response.headers.get("etag");
  if (!etag || !response.ok) return null;
  const headers: [string, string][] = [];
  response.headers.forEach((value, name) => {
    // The body is already decoded, so the encoding headers no longer fit it.
    if (name !== "content-encoding" && name !== "content-length") {
      headers.push([name, value]);
    }
  });
  return {
    etag,
    status: response.status,
    body: await response.clone().arrayBuffer(),
    headers,
  };
}

export function sleep(ms: number): Promise<void> {
  return new Promise((resolve) => setTimeout(resolve, ms));
}
