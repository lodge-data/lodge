/** The view-as session this browser tab is in, if any.
 *
 * Starting a session hands its secret to this tab once. It lives in
 * sessionStorage, so it never reaches another tab and ends with the tab.
 * While it is set, every API request runs as the viewed person, read only,
 * except access administration and sign-in, which stay the administrator's own
 * so the session can be ended and switched. */

export const VIEW_AS_HEADER = "X-Lodge-View-As";
/** What a browser-native read (an image, video, file link or event stream)
 * carries instead, since it cannot send a header. It names the session, never
 * its secret: the server honours it only on a read signed in as the
 * administrator who started that session. */
export const VIEW_AS_QUERY = "view_as";
const STORAGE_KEY = "lodge.viewAs";
const ENDED_KEY = "lodge.viewAsEnded";
/** The code the server answers with when a view-as session can no longer be used. */
export const VIEW_AS_UNAVAILABLE = "view_as_unavailable";

export interface ViewAsState {
  token: string;
  sessionId: string;
  projectId: string;
  tenantId: string | null;
  label: string;
  /** Marked records the viewed person opens that the administrator is not cleared for. */
  withheld: number;
}

type Listener = (state: ViewAsState | null) => void;
const listeners = new Set<Listener>();

function read(): ViewAsState | null {
  try {
    const raw = window.sessionStorage.getItem(STORAGE_KEY);
    if (!raw) return null;
    const parsed = JSON.parse(raw) as Partial<ViewAsState>;
    return typeof parsed.token === "string" &&
      typeof parsed.sessionId === "string" &&
      typeof parsed.projectId === "string" &&
      typeof parsed.label === "string"
      ? {
          token: parsed.token,
          sessionId: parsed.sessionId,
          projectId: parsed.projectId,
          tenantId: parsed.tenantId ?? null,
          label: parsed.label,
          withheld: typeof parsed.withheld === "number" ? parsed.withheld : 0,
        }
      : null;
  } catch {
    return null;
  }
}

let current: ViewAsState | null = typeof window === "undefined" ? null : read();

export function getViewAs(): ViewAsState | null {
  return current;
}

export function setViewAs(next: ViewAsState | null): void {
  current = next;
  try {
    if (next) window.sessionStorage.setItem(STORAGE_KEY, JSON.stringify(next));
    else window.sessionStorage.removeItem(STORAGE_KEY);
  } catch {
    // Storage can be unavailable (private windows). The state still holds
    // for this page, and ending the session clears it.
  }
  listeners.forEach((listener) => listener(next));
}

/** The server refused this tab's view-as session: it ran out, was ended, or
 * its administrator or viewed person lost access. Every further request would
 * be refused too, so end it here and return the tab to the administrator's own
 * view of the project, saying why once it has loaded. */
export function endUnavailableViewAs(token: string, message: string): void {
  // A late answer to the session this tab already left must not end its new one.
  const view = current;
  if (!view || view.token !== token) return;
  try {
    window.sessionStorage.setItem(ENDED_KEY, message);
  } catch {
    // Without storage the tab still returns to the administrator's view.
  }
  returnToProject(view);
}

/** Leave ``view`` for the administrator's own entry to its project. The
 * project's entry, not the current address: the view's unsaved chat and tabs
 * end with it, and the administrator's latest chat resumes. */
export function returnToProject(view: ViewAsState): void {
  setViewAs(null);
  window.location.assign(`/projects/${encodeURIComponent(view.projectId)}`);
}

/** Why the last view-as session ended on its own, once, or null. */
export function takeEndedViewAsNotice(): string | null {
  try {
    const message = window.sessionStorage.getItem(ENDED_KEY);
    window.sessionStorage.removeItem(ENDED_KEY);
    return message;
  } catch {
    return null;
  }
}

export function subscribeViewAs(listener: Listener): () => void {
  listeners.add(listener);
  return () => {
    listeners.delete(listener);
  };
}

const ADMINISTRATOR_OWN = /^\/(admin|auth|users\/me)(\/|\?|$)/;
/** Project data the product serves under ``/admin``. A pipeline workspace
 * reads its definition, runs and connectors here, so the view must read them
 * as the viewed person too, or it shows the administrator's pipeline beside
 * the viewed person's refusals. */
const PROJECT_DATA_UNDER_ADMIN = /^\/admin\/(pipelines|connectors)(\/|\?|$)/;

/** Whether a request to ``path`` (relative to the API base) runs as the viewed person.
 *
 * Administration, sign-in and the administrator's own account settings (such
 * as their language) stay theirs. */
export function runsAsViewed(path: string): boolean {
  return PROJECT_DATA_UNDER_ADMIN.test(path) || !ADMINISTRATOR_OWN.test(path);
}

/** The view-as session ``path`` runs as, or "" when it runs as the signed-in
 * person. Reads coalesce only within one viewer. */
export function viewedSessionKey(path: string): string {
  return runsAsViewed(path) ? (getViewAs()?.sessionId ?? "") : "";
}

/** ``url`` for a browser-native read of ``path`` (relative to the API base),
 * marked to run as the viewed person while this tab views as someone. */
export function viewedReadUrl(url: string, path: string): string {
  const view = getViewAs();
  if (!view || !runsAsViewed(path)) return url;
  const marker = `${VIEW_AS_QUERY}=${encodeURIComponent(view.sessionId)}`;
  return `${url}${url.includes("?") ? "&" : "?"}${marker}`;
}
