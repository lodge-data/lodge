/** Post a ``clear-offline-cache`` message to the active service
 * worker so it purges every cache bucket. Call on logout or
 * tenant switch — the SW keys responses by URL only, so a stale
 * cache from a previous session would otherwise serve another
 * operator's documents while offline. Best-effort: no-op when the
 * SW isn't running (dev server, HTTP fallback, hard refresh
 * before the SW activates). */
export function clearOfflineCache(): void {
  if (typeof navigator === "undefined" || !("serviceWorker" in navigator)) {
    return;
  }
  const controller = navigator.serviceWorker.controller;
  if (!controller) return;
  try {
    controller.postMessage({ type: "clear-offline-cache" });
  } catch {
    // postMessage can throw if the SW is in an inactive state
    // mid-update; safe to swallow.
  }
}
