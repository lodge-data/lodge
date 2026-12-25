const DEFAULT_TTL_MS = 10_000;
const DEFAULT_MAX_BYTES = 16 * 1024 * 1024;
const DEFAULT_MAX_ENTRIES = 64;

import { isAppApiWriteRequest } from "./appApiProxyBridge";
import { utf8ByteLength } from "./appRpcTiming";

/**
 * Methods whose results may be reused within the TTL.
 *
 * `api` carries both reads and writes since the shared SDK modules route
 * everything through it, so the method name alone is not enough to decide:
 * a write served from this cache would silently not happen. `apiBinary` is
 * absent deliberately -- the graph read behind it has its own HTTP cache,
 * and avatars and file content were never cached here.
 */
const CACHEABLE_METHODS = new Set([
  "capabilities",
  "describe",
  "call",
  "api",
  "viewer",
]);

type CacheEntry = {
  promise: Promise<unknown>;
  expiresAt: number;
  size: number;
};

/** JSON with sorted keys and no whitespace: equal values share one key. */
export function canonicalJson(value: unknown): string {
  if (Array.isArray(value)) {
    return `[${value.map(canonicalJson).join(",")}]`;
  }
  if (value && typeof value === "object") {
    const record = value as Record<string, unknown>;
    return `{${Object.keys(record)
      .sort()
      .map((key) => `${JSON.stringify(key)}:${canonicalJson(record[key])}`)
      .join(",")}}`;
  }
  return JSON.stringify(value) ?? "null";
}

function jsonBytes(value: unknown): number {
  const encoded = JSON.stringify(value);
  return encoded === undefined ? 0 : utf8ByteLength(encoded);
}

/**
 * Reads of work in progress -- uploads, pipeline runs, operation runs and their
 * events, and a video storyboard that may still be building. Apps poll these
 * until the work finishes, so a settled answer is never reused: it would hold
 * a finished run (or a pending storyboard) at its earlier status for the TTL.
 */
const LIVE_STATE_PATH =
  /\/(?:files\/upload|pipeline-runs|operation-runs)(?:\/|$)|\/tables\/[^/]+\/live-source-row$|\/files\/[^/]+\/storyboard$/;

function isLiveStateRead(method: string, args: unknown): boolean {
  if (!CACHEABLE_METHODS.has(method) || !args || typeof args !== "object") {
    return false;
  }
  const path = (args as { path?: unknown }).path;
  return (
    typeof path === "string" &&
    LIVE_STATE_PATH.test(path) &&
    !isAppApiWriteRequest(args)
  );
}

export function isCacheableAppRead(method: string, args: unknown): boolean {
  if (!CACHEABLE_METHODS.has(method)) return false;
  if (isLiveStateRead(method, args)) return false;
  return !isAppApiWriteRequest(args);
}

export class AppRpcReadCache {
  private readonly entries = new Map<string, CacheEntry>();
  private readonly now: () => number;
  private readonly ttlMs: number;
  private readonly maxBytes: number;
  private readonly maxEntries: number;
  private readonly scope?: () => number;
  private lastScope: number | undefined;
  private totalBytes = 0;

  constructor(
    now: () => number = Date.now,
    ttlMs = DEFAULT_TTL_MS,
    maxBytes = DEFAULT_MAX_BYTES,
    maxEntries = DEFAULT_MAX_ENTRIES,
    scope?: () => number,
  ) {
    this.now = now;
    this.ttlMs = ttlMs;
    this.maxBytes = maxBytes;
    this.maxEntries = maxEntries;
    this.scope = scope;
    this.lastScope = scope?.();
  }

  private syncScope(): void {
    if (!this.scope) return;
    const current = this.scope();
    if (current !== this.lastScope) {
      this.clear();
      this.lastScope = current;
    }
  }

  run(
    method: string,
    args: unknown,
    load: () => Promise<unknown>,
  ): Promise<unknown> {
    this.syncScope();
    // Identical live-state reads still share one request while it is in
    // flight; the entry is dropped as soon as it settles.
    const live = isLiveStateRead(method, args);
    if (!live && !isCacheableAppRead(method, args)) return load();
    const key = `${method}:${canonicalJson(args)}`;
    const existing = this.entries.get(key);
    if (existing && existing.expiresAt > this.now()) {
      this.entries.delete(key);
      this.entries.set(key, existing);
      return existing.promise;
    }
    if (existing) this.delete(key, existing);

    const promise = load();
    const entry: CacheEntry = {
      promise,
      expiresAt: Number.POSITIVE_INFINITY,
      size: 0,
    };
    this.entries.set(key, entry);
    this.evict();
    void promise.then(
      (result) => {
        if (this.entries.get(key) !== entry) return;
        if (live) {
          this.delete(key, entry);
          return;
        }
        const size = jsonBytes(result);
        if (size > this.maxBytes) {
          this.delete(key, entry);
          return;
        }
        entry.size = size;
        entry.expiresAt = this.now() + this.ttlMs;
        this.totalBytes += size;
        this.evict();
      },
      () => {
        if (this.entries.get(key) === entry) this.delete(key, entry);
      },
    );
    return promise;
  }

  clear(): void {
    this.entries.clear();
    this.totalBytes = 0;
  }

  private delete(key: string, entry: CacheEntry): void {
    if (!this.entries.delete(key)) return;
    this.totalBytes -= entry.size;
  }

  private evict(): void {
    while (
      this.entries.size > this.maxEntries ||
      this.totalBytes > this.maxBytes
    ) {
      const oldest = this.entries.entries().next().value as
        [string, CacheEntry] | undefined;
      if (!oldest) return;
      this.delete(oldest[0], oldest[1]);
    }
  }
}

const MAX_SHARED_WORKSPACE_CACHES = 8;
const sharedWorkspaceCaches = new Map<string, AppRpcReadCache>();

/**
 * Reuse short-lived reads across workspace tab switches for the same project
 * and app workspace while invalidating immediately on any auth, branch,
 * view-as, or write change via ``scope``.
 */
export function sharedWorkspaceReadCache(
  scopeKey: string,
  scope: () => number,
): AppRpcReadCache {
  const existing = sharedWorkspaceCaches.get(scopeKey);
  if (existing) {
    sharedWorkspaceCaches.delete(scopeKey);
    sharedWorkspaceCaches.set(scopeKey, existing);
    return existing;
  }
  const created = new AppRpcReadCache(
    Date.now,
    DEFAULT_TTL_MS,
    DEFAULT_MAX_BYTES,
    DEFAULT_MAX_ENTRIES,
    scope,
  );
  sharedWorkspaceCaches.set(scopeKey, created);
  while (sharedWorkspaceCaches.size > MAX_SHARED_WORKSPACE_CACHES) {
    const oldest = sharedWorkspaceCaches.keys().next().value as
      | string
      | undefined;
    if (!oldest) break;
    sharedWorkspaceCaches.get(oldest)?.clear();
    sharedWorkspaceCaches.delete(oldest);
  }
  return created;
}

export function clearWorkspaceReadCache(scopeKey?: string): void {
  if (scopeKey !== undefined) {
    sharedWorkspaceCaches.get(scopeKey)?.clear();
    sharedWorkspaceCaches.delete(scopeKey);
    return;
  }
  for (const cache of sharedWorkspaceCaches.values()) cache.clear();
  sharedWorkspaceCaches.clear();
}
