/**
 * Ref-counted in-flight GET coalescing.
 *
 * When multiple callers issue the same GET path concurrently (mount fan-out,
 * React StrictMode double effects, split panes), share a single underlying
 * network request even when callers pass their own ``AbortSignal``.
 *
 * A single caller aborting rejects only that caller's promise; the shared
 * request is aborted only once every active waiter has aborted.
 */

interface InflightGetEntry {
  promise: Promise<unknown>;
  controller: AbortController;
  waiters: number;
}

const inflightGets = new Map<string, InflightGetEntry>();

export function abortReason(signal: AbortSignal): unknown {
  return (
    signal.reason ??
    new DOMException("The operation was aborted.", "AbortError")
  );
}

function attachWaiter<T>(
  entry: InflightGetEntry,
  signal: AbortSignal | null | undefined,
): Promise<T> {
  if (!signal) {
    entry.waiters += 1;
    return entry.promise as Promise<T>;
  }
  if (signal.aborted) {
    return Promise.reject(abortReason(signal));
  }
  entry.waiters += 1;
  return new Promise<T>((resolve, reject) => {
    let settled = false;
    const onAbort = () => {
      if (settled) return;
      settled = true;
      entry.waiters -= 1;
      if (entry.waiters <= 0) {
        entry.controller.abort(abortReason(signal));
      }
      reject(abortReason(signal));
    };
    signal.addEventListener("abort", onAbort, { once: true });
    entry.promise.then(
      (value) => {
        if (settled) return;
        settled = true;
        signal.removeEventListener("abort", onAbort);
        resolve(value as T);
      },
      (error) => {
        if (settled) return;
        settled = true;
        signal.removeEventListener("abort", onAbort);
        reject(error);
      },
    );
  });
}

export function runCoalescedGet<T>(
  key: string,
  signal: AbortSignal | null | undefined,
  start: (sharedSignal: AbortSignal) => Promise<T>,
): Promise<T> {
  if (signal?.aborted) {
    return Promise.reject(abortReason(signal));
  }
  const existing = inflightGets.get(key);
  // An entry every earlier waiter abandoned stays in the map until its
  // rejection settles. A caller arriving in that window (a remount, StrictMode's
  // second effect) starts a fresh request instead of inheriting their abort.
  if (existing && !existing.controller.signal.aborted) {
    return attachWaiter<T>(existing, signal);
  }
  const controller = new AbortController();
  const promise = start(controller.signal);
  const entry: InflightGetEntry = { promise, controller, waiters: 0 };
  inflightGets.set(key, entry);
  // Two-arg .then avoids spawning a dangling rejected chain like .finally().
  const evict = () => {
    if (inflightGets.get(key) === entry) {
      inflightGets.delete(key);
    }
  };
  promise.then(evict, evict);
  return attachWaiter<T>(entry, signal);
}
