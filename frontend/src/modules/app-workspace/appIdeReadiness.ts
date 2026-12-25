import { ApiRequestError } from "@/api/client";
import type { AppIdeSessionStatus } from "./types";
import { defineSourceText } from "@/lib/i18n";


export class AppIdeReadinessTimeoutError extends Error {
  constructor() {
    super(
      "The app editor did not become ready in time. Retry the connection without closing the session.",
    );
    this.name = "AppIdeReadinessTimeoutError";
  }
}

function abortError(): DOMException {
  return new DOMException("The readiness check was cancelled.", "AbortError");
}

function delay(milliseconds: number, signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    if (signal.aborted) {
      reject(abortError());
      return;
    }
    const onAbort = () => {
      clearTimeout(timeout);
      reject(abortError());
    };
    const timeout = setTimeout(() => {
      signal.removeEventListener("abort", onAbort);
      resolve();
    }, milliseconds);
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

export async function pollAppIdeSessionReady({
  read,
  signal,
  attempts = 60,
  intervalMs = 250,
  timeoutMs = 15_000,
  wait = delay,
}: {
  read: (signal: AbortSignal) => Promise<AppIdeSessionStatus>;
  signal: AbortSignal;
  attempts?: number;
  intervalMs?: number;
  timeoutMs?: number;
  wait?: (milliseconds: number, signal: AbortSignal) => Promise<void>;
}): Promise<AppIdeSessionStatus> {
  if (!Number.isInteger(attempts) || attempts < 1) {
    throw new Error(defineSourceText("Readiness polling requires at least one attempt."));
  }
  if (!Number.isFinite(timeoutMs) || timeoutMs <= 0) {
    throw new Error(defineSourceText("Readiness polling requires a positive timeout."));
  }
  const pollController = new AbortController();
  const onAbort = () => pollController.abort();
  signal.addEventListener("abort", onAbort, { once: true });
  const timeout = setTimeout(() => pollController.abort(), timeoutMs);
  try {
    for (let attempt = 0; attempt < attempts; attempt += 1) {
      if (pollController.signal.aborted) throw abortError();
      try {
        const status = await read(pollController.signal);
        if (status.ready) return status;
      } catch (error) {
        if (pollController.signal.aborted) throw abortError();
        if (
          error instanceof ApiRequestError &&
          ![502, 503, 504].includes(error.status)
        ) {
          throw error;
        }
        // Network failures and explicit gateway startup statuses are transient.
      }
      if (attempt + 1 < attempts) {
        await wait(intervalMs, pollController.signal);
      }
    }
  } catch (error) {
    if (signal.aborted) throw abortError();
    if (pollController.signal.aborted) throw new AppIdeReadinessTimeoutError();
    throw error;
  } finally {
    clearTimeout(timeout);
    signal.removeEventListener("abort", onAbort);
  }
  throw new AppIdeReadinessTimeoutError();
}
