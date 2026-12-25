import { apiFetch } from "@/api/client";
import { apiReadScope } from "@/api/readScope";

/** Shares one gesture's reads; never persists across branch, auth, transport or writes. */
export const ENTITY_READ_SHARE_MS = 2_000;
const MAX_READS = 16;
interface Read {
  at: number;
  completedAt?: number;
  preparations: number;
  promise: Promise<unknown>;
  value?: unknown;
}
const reads = new Map<string, Read>();
let scope = apiReadScope();

function currentReads() {
  if (scope !== apiReadScope()) {
    reads.clear();
    scope = apiReadScope();
  }
  return reads;
}

function isShared(entry: Read, now: number): boolean {
  return entry.preparations > 0 || entry.completedAt === undefined || now - entry.at < ENTITY_READ_SHARE_MS;
}

export function peekEntityRead<T>(path: string, now = Date.now()): T | undefined {
  const hit = currentReads().get(path);
  return hit && isShared(hit, now) ? hit.value as T | undefined : undefined;
}

export function entityRead<T>(path: string, now = Date.now()): Promise<T> {
  const cache = currentReads();
  const hit = cache.get(path);
  if (hit && isShared(hit, now)) {
    cache.delete(path);
    cache.set(path, hit);
    return hit.promise as Promise<T>;
  }
  for (const [key, entry] of cache) {
    if (!isShared(entry, now)) cache.delete(key);
  }
  if (cache.size >= MAX_READS) {
    const key = [...cache].find(([, entry]) => entry.preparations === 0)?.[0] ?? cache.keys().next().value!;
    cache.delete(key);
  }
  const started = Date.now();
  const entry: Read = { at: now, preparations: 0, promise: apiFetch<T>(path) };
  cache.set(path, entry);
  entry.promise.then((value) => {
    entry.value = value;
    // Retain the caller's clock for deterministic tests.
    entry.completedAt = now + Date.now() - started;
    entry.at = entry.completedAt;
  }, () => {
    if (cache.get(path) === entry) cache.delete(path);
  });
  return entry.promise as Promise<T>;
}

/** Hold a card's sections through preparation, then share one completion window. */
export async function prepareEntityReads(prepared: readonly Promise<unknown>[]): Promise<void> {
  const promises = new Set(prepared);
  const entries = [...currentReads().values()].filter(entry => promises.has(entry.promise));
  for (const entry of entries) entry.preparations += 1;
  try {
    await Promise.all(prepared);
    const completedAt = Math.max(...entries.map(entry => entry.completedAt!));
    for (const entry of entries) entry.at = Math.max(entry.at, completedAt);
  } finally {
    for (const entry of entries) entry.preparations -= 1;
  }
}

export function forgetEntityReads(): void {
  reads.clear();
}
