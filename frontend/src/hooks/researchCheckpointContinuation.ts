import { apiFetchStream } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";


const ATTACH_TIMEOUT_MS = 5 * 60 * 1000;

function delayWithAbort(delayMs: number, signal: AbortSignal): Promise<void> {
  if (signal.aborted) {
    return Promise.reject(new DOMException("Aborted", "AbortError"));
  }
  return new Promise((resolve, reject) => {
    const onAbort = () => {
      globalThis.clearTimeout(timer);
      reject(new DOMException("Aborted", "AbortError"));
    };
    const timer = globalThis.setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, delayMs);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

export async function waitForCheckpointContinuation(
  conversationId: string,
  signal: AbortSignal,
): Promise<Response | null> {
  const deadline = Date.now() + ATTACH_TIMEOUT_MS;
  let delayMs = 250;
  while (!signal.aborted && Date.now() < deadline) {
    const response = await apiFetchStream(
      `/research/stream/${conversationId}/attach`,
      { signal },
    );
    if (response.ok && response.body) return response;
    if (response.status !== 404) {
      throw new Error(defineSourceText("Continuation attach failed: {value0}", { value0: response.status }));
    }
    await delayWithAbort(delayMs, signal);
    delayMs = Math.min(Math.ceil(delayMs * 1.5), 2_000);
  }
  return null;
}
