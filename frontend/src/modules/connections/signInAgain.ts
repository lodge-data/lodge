import { authorizeHref } from "./directory/loginIdentity";

/** Set by the server when signing in again completes or is cancelled at the provider. */
export const SIGNIN_PARAM = "signin";
/** Runs started by the server after signing in again: `runId:conn1.conn2,runId2:conn3`. */
export const RUNS_PARAM = "runs";

/** Parse `runs` query param into runId -> connectionIds. Ignores malformed entries. */
export function parseRunsParam(raw: string | null): Map<string, string[]> {
  const result = new Map<string, string[]>();
  if (!raw) return result;
  for (const entry of raw.split(",")) {
    const colon = entry.indexOf(":");
    if (colon <= 0) continue;
    const runId = entry.slice(0, colon).trim();
    const connections = entry
      .slice(colon + 1)
      .split(".")
      .map((id) => id.trim())
      .filter(Boolean);
    if (runId && connections.length > 0) result.set(runId, connections);
  }
  return result;
}

/**
 * The provider sign-in that refreshes one existing login in place. The server
 * keeps its id, who can use it and what it may do, restarts stopped connections,
 * and starts pipelines that sync them before redirecting back to `returnTo`.
 */
export function signInAgainUrl({
  connectorType,
  accountId,
  projectId,
  returnTo,
  extra,
}: {
  connectorType: string;
  accountId: string;
  projectId: string;
  returnTo: string;
  extra?: Record<string, string>;
}): string {
  return authorizeHref(connectorType, {
    project_id: projectId,
    account_id: accountId,
    next: returnTo,
    ...extra,
  });
}

/** Leaves Lodge for the provider's sign-in. */
export function goToSignIn(url: string): void {
  window.location.assign(url);
}
