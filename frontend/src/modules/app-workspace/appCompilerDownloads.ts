import { defineSourceText } from "@/lib/i18n";

const ATTEMPTS = 3;
const FIRST_WAIT_MS = 400;

const wait = (ms: number) =>
  new Promise<void>((resolve) => globalThis.setTimeout(resolve, ms));

/**
 * Download something a build needs, trying again when the connection drops.
 *
 * A browser reports a dropped connection as a bare "Failed to fetch". Whoever
 * reads that, person or agent, looks for the fault in the app's code, so what
 * could not be downloaded is named.
 */
export async function downloadForBuild<T>(
  what: string,
  download: () => Promise<T>,
  waitMs = FIRST_WAIT_MS,
): Promise<T> {
  for (let attempt = 1; ; attempt += 1) {
    try {
      return await download();
    } catch (error) {
      if (isAbort(error)) throw connectionProblem(what);
      if (!isDroppedConnection(error)) throw error;
      if (attempt >= ATTEMPTS) throw connectionProblem(what);
      await wait(waitMs * attempt);
    }
  }
}

function connectionProblem(what: string): Error {
  return new Error(
    defineSourceText(
      "Could not download {value0}. This is a connection problem, not a problem in the app's code. Run the app again.",
      { value0: what },
    ),
  );
}

function isAbort(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

function isDroppedConnection(error: unknown): boolean {
  const message = error instanceof Error ? error.message : String(error);
  return /failed to fetch|networkerror|load failed/i.test(message);
}
