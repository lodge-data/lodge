import { apiFetch, apiFetchStream } from "@/api/client";
import { abortableWait } from "@/lib/abortableWait";
import { describeCaughtStreamError } from "@/modules/research-agent/streamErrorModel";
import type { APIMessage } from "@/modules/research-agent/researchMessageTypes";
import { StreamClosedEarlyError } from "./researchStreamPump";

/** Waits before each reconnect attempt after a stream drops mid-run. A
 *  replica restart usually clears within seconds; changing wifi or waking a
 *  laptop can take most of a minute. */
export const RECONNECT_DELAYS_MS = [
  1_000, 2_000, 4_000, 8_000, 15_000, 15_000, 15_000,
] as const;

/** Waits between looks for the run a new message was refused over. */
const FIND_LIVE_RUN_DELAYS_MS = [0, 1_000, 2_000, 4_000] as const;

export type DroppedRunRecovery =
  /** The run is still going: show the saved transcript, then tail the run. */
  | { kind: "live"; transcript: APIMessage[]; stream: Response }
  /** The run is over: the saved transcript is the whole story. */
  | { kind: "ended"; transcript: APIMessage[] };

type AttachOutcome =
  | { kind: "live"; stream: Response }
  | { kind: "ended" }
  | { kind: "retry" }
  | { kind: "refused" };

async function attachToRun(
  conversationId: string,
  signal: AbortSignal,
): Promise<AttachOutcome> {
  const response = await apiFetchStream(
    `/research/stream/${conversationId}/attach`,
    { signal },
  );
  if (response.ok && response.body) return { kind: "live", stream: response };
  // Release the connection of an attach that will not be read.
  void response.body?.cancel();
  if (response.status === 404) return { kind: "ended" };
  // A gateway or overloaded replica answers 5xx while it restarts; anything
  // else (signed out, no access) will not change by waiting.
  return response.status >= 500 ? { kind: "retry" } : { kind: "refused" };
}

export interface LiveRun {
  transcript: APIMessage[];
  stream: Response;
}

/** The run going in a conversation right now, or null when there is none to
 *  join. The server just said there is one, so a network blip or a restarting
 *  replica is worth another look. Aborts propagate. */
export async function findLiveRun(
  conversationId: string,
  signal: AbortSignal,
): Promise<LiveRun | null> {
  for (const delayMs of FIND_LIVE_RUN_DELAYS_MS) {
    if (delayMs > 0) await abortableWait(delayMs, signal);
    try {
      // Before the attach, so the two agree (see ``recoverDroppedRun``).
      const transcript = await readTranscript(conversationId, signal);
      const attach = await attachToRun(conversationId, signal);
      if (attach.kind === "live") return { transcript, stream: attach.stream };
      if (attach.kind !== "retry") return null;
    } catch (error) {
      if (isAbortError(error)) throw error;
      if (!isDroppedStream(error)) return null;
    }
  }
  // The caller reports the refusal it already has.
  return null;
}

function readTranscript(
  conversationId: string,
  signal: AbortSignal,
): Promise<APIMessage[]> {
  return apiFetch<APIMessage[]>(`/research/conversations/${conversationId}`, {
    signal,
  });
}

export function isAbortError(error: unknown): boolean {
  return error instanceof Error && error.name === "AbortError";
}

/** A stream that broke off mid-run, as opposed to a run that failed. */
export function isDroppedStream(error: unknown): boolean {
  if (error instanceof StreamClosedEarlyError) return true;
  if (!(error instanceof Error) || isAbortError(error)) return false;
  return describeCaughtStreamError(error).kind === "network";
}

/** After the live stream of a run drops, find out what became of the run.
 *
 *  The transcript is read before the attach so the two agree: while the run is
 *  live the server leaves its unfinished turn out of the transcript and the
 *  attach replays that turn from its start, and once the run has ended the
 *  transcript is read again so it holds the finished turn. Returns null when
 *  the server cannot be reached within the reconnect budget or refuses the
 *  attach; the caller then reports the drop. Aborts propagate. */
export async function recoverDroppedRun(
  conversationId: string,
  signal: AbortSignal,
): Promise<DroppedRunRecovery | null> {
  for (const delayMs of RECONNECT_DELAYS_MS) {
    await abortableWait(delayMs, signal);
    try {
      const transcript = await readTranscript(conversationId, signal);
      const attach = await attachToRun(conversationId, signal);
      if (attach.kind === "live") {
        return { kind: "live", transcript, stream: attach.stream };
      }
      if (attach.kind === "ended") {
        return { kind: "ended", transcript: await readTranscript(conversationId, signal) };
      }
      if (attach.kind === "refused") return null;
    } catch (error) {
      if (isAbortError(error)) throw error;
      // The server is still unreachable: wait and try again.
    }
  }
  return null;
}
