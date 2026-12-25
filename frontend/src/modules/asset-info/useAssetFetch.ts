import { useCallback, useEffect, useState } from "react";
import { apiFetch, readIdentityKey } from "@/api/client";
import { apiErrorCode } from "@/api/response";
import { useI18n } from "@/lib/i18n";
import { defineText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

const MAX_ASSET_FETCH_CACHE_ENTRIES = 64;
const assetFetchCache = new Map<string, unknown>();
type PendingRead = { valid: boolean; onDenied: (error: unknown) => void };
const pendingReads = new Map<string, Set<PendingRead>>();
const AUTH_BOUNDARY_EVENT = "lodge:auth-boundary-changed";

function clearAssetFetchCache() {
  assetFetchCache.clear();
  for (const reads of pendingReads.values()) {
    for (const read of reads) read.valid = false;
  }
}

function invalidatePendingReads(key: string, error: unknown) {
  for (const read of pendingReads.get(key) ?? []) {
    if (!read.valid) continue;
    read.valid = false;
    read.onDenied(error);
  }
}

if (typeof window !== "undefined") {
  window.addEventListener(AUTH_BOUNDARY_EVENT, clearAssetFetchCache);
}

export type AssetFetchState<T> =
  | { status: "loading" }
  | { status: "ready"; data: T }
  | { status: "error"; message: LocalizedText; code?: string };

export type AssetFetchResult<T> = AssetFetchState<T> & {
  refetch: () => void;
};

/** A cached read without touching its recency: safe to call while rendering. */
function peekCachedAsset<T>(key: string | null): T | null {
  return key && assetFetchCache.has(key) ? (assetFetchCache.get(key) as T) : null;
}

function readCachedAsset<T>(key: string | null): T | null {
  const cached = peekCachedAsset<T>(key);
  if (cached === null || !key) return cached;
  assetFetchCache.delete(key);
  assetFetchCache.set(key, cached);
  return cached;
}

function writeCachedAsset<T>(key: string, data: T) {
  if (assetFetchCache.has(key)) assetFetchCache.delete(key);
  assetFetchCache.set(key, data);
  if (assetFetchCache.size <= MAX_ASSET_FETCH_CACHE_ENTRIES) return;
  const oldestKey = assetFetchCache.keys().next().value as string | undefined;
  if (oldestKey) assetFetchCache.delete(oldestKey);
}

/** Put an already-read response under the path that would read it, so a page
 * opening that path paints at once (it still revalidates in the background).
 * Keyed by the current branch identity, like every other cached read. */
export function seedAssetFetch<T>(path: string, data: T) {
  writeCachedAsset(readIdentityKey(path), data);
}

function cachedState<T>(key: string | null): AssetFetchState<T> {
  const cached = peekCachedAsset<T>(key);
  return cached === null ? { status: "loading" } : { status: "ready", data: cached };
}

function inaccessibleStatus(err: unknown): number | undefined {
  if (err === null || typeof err !== "object" || !("status" in err)) return;
  return err.status === 401 || err.status === 403 || err.status === 404
    ? err.status
    : undefined;
}

/** Typed GET with cancel-on-unmount and a bounded hot-page cache. Info pages
 * are common back/forward targets; cached data paints instantly while the
 * hook still revalidates in the background. */
export function useAssetFetch<T>(path: string | null): AssetFetchResult<T> {
  const { t: i18nT } = useI18n();
  const identity = path ? readIdentityKey(path) : null;
  const [entry, setEntry] = useState<{
    identity: string | null;
    state: AssetFetchState<T>;
  }>(() => {
    const cached = readCachedAsset<T>(identity);
    return {
      identity,
      state: cached ? { status: "ready", data: cached } : { status: "loading" },
    };
  });
  const [reloadKey, setReloadKey] = useState(0);
  const refetch = useCallback(() => setReloadKey((key) => key + 1), []);

  useEffect(() => {
    if (!path) {
      let cancelled = false;
      queueMicrotask(() => {
        if (!cancelled)
          setEntry({ identity: null, state: {
            status: "error",
            message: i18nT("Missing asset identifier"),
          } });
      });
      return () => {
        cancelled = true;
      };
    }
    let cancelled = false;
    // The same path names different rows on Main and on each branch.
    const key = readIdentityKey(path);
    const pending: PendingRead = {
      valid: true,
      onDenied: (error) => {
        if (!cancelled) setEntry({
          identity: key,
          state: {
            status: "error",
            message: error instanceof Error ? error.message : defineText("Failed to load"),
            code: apiErrorCode(error),
          },
        });
      },
    };
    const reads = pendingReads.get(key) ?? new Set<PendingRead>();
    reads.add(pending);
    pendingReads.set(key, reads);
    const release = () => {
      reads.delete(pending);
      if (reads.size === 0 && pendingReads.get(key) === reads) pendingReads.delete(key);
    };
    const cached = reloadKey === 0 ? readCachedAsset<T>(key) : null;
    if (cached) {
      queueMicrotask(() => {
        if (!cancelled && pending.valid)
          setEntry({ identity: key, state: { status: "ready", data: cached } });
      });
    } else {
      queueMicrotask(() => {
        if (!cancelled && pending.valid)
          setEntry({ identity: key, state: { status: "loading" } });
      });
    }
    apiFetch<T>(path)
      .then((data) => {
        if (cancelled || !pending.valid) return;
        writeCachedAsset(key, data);
        setEntry({ identity: key, state: { status: "ready", data } });
      })
      .catch((err) => {
        if (!cancelled && pending.valid) {
          const inaccessible = inaccessibleStatus(err);
          if (cached && !inaccessible) return;
          if (inaccessible === 401) {
            for (const pendingKey of pendingReads.keys()) invalidatePendingReads(pendingKey, err);
            clearAssetFetchCache();
          }
          else if (inaccessible) {
            assetFetchCache.delete(key);
            invalidatePendingReads(key, err);
          }
          setEntry({
            identity: key,
            state: {
              status: "error",
              message:
                err instanceof Error ? err.message : defineText("Failed to load"),
              code: apiErrorCode(err),
            },
          });
        }
      })
      .finally(release);
    return () => {
      cancelled = true;
      release();
    };
  }, [i18nT, identity, path, reloadKey]);

  // On a path change the entry still holds the previous path's read until
  // the effect runs; a cached answer for the new path paints in this render.
  const state: AssetFetchState<T> =
    entry.identity === identity ? entry.state : cachedState<T>(identity);
  return { ...state, refetch };
}
