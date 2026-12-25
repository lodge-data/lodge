/**
 * What a caller can learn about each HTTP attempt made on its behalf, without
 * the response body or anything in the request.
 *
 * `apiFetch` returns parsed data, so the status line and headers are gone by
 * the time the caller sees a result. The app workspace host needs two facts
 * from them (the status, and how long the server says it spent), so the
 * request's own AbortSignal doubles as the key: the host registers an
 * observer for the signal it passes, and the transport reports every attempt
 * made with that signal, including the retry after a session refresh.
 */

export interface ApiAttemptObservation {
  status: number;
  /** The server's own handler time from `Server-Timing: total;dur=`, if sent. */
  serverMs: number | null;
}

type ApiAttemptObserver = (observation: ApiAttemptObservation) => void;

const observers = new WeakMap<AbortSignal, ApiAttemptObserver>();

export function observeApiAttempts(
  signal: AbortSignal,
  observer: ApiAttemptObserver,
): void {
  observers.set(signal, observer);
}

export function hasApiAttemptObserver(
  signal: AbortSignal | null | undefined,
): boolean {
  return Boolean(signal && observers.has(signal));
}

/** `total;dur=12.3` (optionally among other metrics) as milliseconds. */
export function parseServerTimingMs(header: string | null): number | null {
  if (!header) return null;
  for (const metric of header.split(",")) {
    const [name, ...params] = metric.trim().split(";");
    if (name.trim() !== "total") continue;
    for (const param of params) {
      const [key, value] = param.trim().split("=");
      if (key === "dur") {
        const ms = Number(value);
        return Number.isFinite(ms) && ms >= 0 ? ms : null;
      }
    }
  }
  return null;
}

export function reportApiAttempt(
  signal: AbortSignal | null | undefined,
  response: Response,
): void {
  const observer = signal ? observers.get(signal) : undefined;
  if (!observer) return;
  try {
    observer({
      status: response.status,
      serverMs: parseServerTimingMs(response.headers.get("Server-Timing")),
    });
  } catch {
    // Timing is instrumentation: a failing observer must never fail the
    // request it observes.
  }
}
