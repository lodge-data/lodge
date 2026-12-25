import { defineSourceText } from "@/lib/i18n";

export const MAX_REALTIME_AUTH_RETRIES = 3;

export interface RealtimeAuthRetryDecision {
  nextFailureCount: number;
  retryDelayMs: number | null;
  terminalError: string | null;
}

export function resetRealtimeAuthRetryCount<TId>(
  previousId: TId,
  nextId: TId,
  currentFailureCount: number,
): number {
  return previousId === nextId ? currentFailureCount : 0;
}

export function evaluateRealtimeAuthRetry(
  currentFailureCount: number,
  reason?: string | null,
): RealtimeAuthRetryDecision {
  const nextFailureCount = currentFailureCount + 1;
  const shouldRetry = nextFailureCount <= MAX_REALTIME_AUTH_RETRIES;
  return {
    nextFailureCount,
    retryDelayMs: shouldRetry ? nextFailureCount * 500 : null,
    terminalError: shouldRetry ? null : realtimeAuthFailureMessage(reason),
  };
}

/**
 * The sentence an editor shows when collaboration refuses to connect.
 *
 * Hocuspocus reports a refusal as a machine reason. "permission-denied" is
 * its default for any rejected handshake; "service-unavailable" is what the
 * Lodge realtime server sends when the deployment cannot admit collaboration
 * at all, which is an operator problem, not the viewer's access.
 */
export function realtimeAuthFailureMessage(reason?: string | null): string {
  if (reason === "service-unavailable") {
    return defineSourceText(
      "Live collaboration is unavailable on this deployment. An administrator needs to finish its realtime configuration.",
    );
  }
  if (!reason || reason === "permission-denied") {
    return defineSourceText(
      "Live collaboration refused this session: your access may have changed or the session expired. Reload to try again.",
    );
  }
  return reason;
}
