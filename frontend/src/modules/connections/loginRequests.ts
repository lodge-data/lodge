import { abortableWait } from "@/lib/abortableWait";
import { usePolledFetch } from "@/hooks/usePolledFetch";
import { apiFetch, hasApiStatus } from "@/api/client";
import { usePolledGet } from "@/hooks/usePolledGet";

/** Someone in the project, as a sign-in request names them. */
export interface RequestPerson {
  id: string;
  name: string | null;
}

/** An open ask for a teammate to put one source on their own login. */
export interface LoginRequest {
  id: string;
  connector_id: string;
  connector_name: string;
  connector_type: string;
  requested_by: RequestPerson;
  recipient: RequestPerson;
  created_at: string;
  /** Sent only to the teammate asked: what their login must allow so the
   *  source loses nothing. */
  needs?: { allowed_actions: string[]; background: boolean };
  /** Sent only to the teammate asked: their logins the source can switch to
   *  with nothing lost, newest first. Every one listed works. */
  logins?: OfferedLogin[];
}

/** One of the viewer's own logins a request can be answered with. */
export interface OfferedLogin {
  id: string;
  display_name: string;
  created_at: string;
}

export interface LoginRequests {
  /** Asked of the viewer. */
  incoming: LoginRequest[];
  /** Asked of someone else; sent only to people who can change sources. */
  outgoing: LoginRequest[];
  /** Whether the viewer may ask a teammate (they can change sources). */
  can_ask: boolean;
}

export interface Teammate {
  id: string;
  name: string | null;
  email: string;
}

/** The logins every source in the card can switch to, in the server's order. */
export function loginsForAll(items: LoginRequest[]): OfferedLogin[] {
  const [first, ...rest] = items.map((item) => item.logins ?? []);
  return (first ?? []).filter((login) =>
    rest.every((logins) => logins.some((other) => other.id === login.id)),
  );
}

const BASE = "/connectors/login-requests";

export function askTeammate(
  projectId: string,
  recipientId: string,
  connectorIds: string[],
) {
  return apiFetch<{ request_ids: string[] }>(BASE, {
    method: "POST",
    body: JSON.stringify({
      project_id: projectId,
      recipient_user_id: recipientId,
      connector_ids: connectorIds,
    }),
  });
}

export function answerWithLogin(requestId: string, accountId: string) {
  return apiFetch(`${BASE}/${encodeURIComponent(requestId)}/fulfill`, {
    method: "POST",
    body: JSON.stringify({ account_id: accountId }),
  });
}

export function declineRequest(requestId: string) {
  return apiFetch(`${BASE}/${encodeURIComponent(requestId)}/decline`, {
    method: "POST",
  });
}

export function cancelRequest(requestId: string) {
  return apiFetch(`${BASE}/${encodeURIComponent(requestId)}/cancel`, {
    method: "POST",
  });
}

/** The project's open sign-in requests; `reload` refetches after any answer. */
export function useLoginRequests(projectId: string) {
  const path = `${BASE}?project_id=${encodeURIComponent(projectId)}`;
  return usePolledFetch(
    path,
    async (signal) => {
      const read = () => apiFetch<LoginRequests>(path, { signal });
      try {
        return await read();
      } catch (error) {
        // Retry this small read once when a replica drops the connection.
        if (!hasApiStatus(error, 502)) throw error;
        await abortableWait(750, signal);
        return read();
      }
    },
    null,
  );
}

/** The project's people who could be asked to sign in. */
export function useTeammates(projectId: string) {
  return usePolledGet<Teammate[]>(
    `${BASE}/teammates?project_id=${encodeURIComponent(projectId)}`,
    null,
  );
}
