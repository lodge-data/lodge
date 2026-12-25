import { apiReadScope } from "./readScope";
import { handleNetworkPreparation } from "./networkPreparation";
import {
  arrayBufferCacheRequest,
  cachedArrayBufferResponse,
  storeArrayBufferResponse,
} from "./arrayBufferCache";
import {
  requestApi as requestApiWithTransport,
  hasApiFetchTransport,
  setApiFetchTransport,
  type ApiFetchTransport,
  type ApiRequestInit,
} from "./transport";
import {
  apiEnvironmentHeaders,
  BASE_URL,
  getApiEnvironmentContext,
  readIdentityKey,
  setApiEnvironmentContext,
  type ApiEnvironmentContext,
} from "./environmentContext";
import {
  ApiRequestError,
  hasApiStatus,
  handleArrayBufferResponse,
  handleResponse,
} from "./response";
import { hasApiAttemptObserver, reportApiAttempt } from "./responseObserver";
import { runCoalescedGet } from "./inflightReads";
import { viewedSessionKey } from "./viewAs";
import { defineText, getActiveLocale } from "@/lib/i18n";

export { setApiFetchTransport, type ApiFetchTransport, type ApiRequestInit };
export {
  apiEnvironmentHeaders,
  BASE_URL,
  getApiEnvironmentContext,
  readIdentityKey,
  setApiEnvironmentContext,
  type ApiEnvironmentContext,
};
export { ApiRequestError, hasApiStatus };

async function requestApi(path: string, init: ApiRequestInit): Promise<Response> {
  const headers = new Headers(init.headers);
  if (!headers.has("Accept-Language")) {
    headers.set("Accept-Language", getActiveLocale());
  }
  const response = await requestApiWithTransport(BASE_URL, path, {
    ...init,
    headers,
  });
  reportApiAttempt(init.signal, response);
  return response;
}

let refreshPromise: Promise<RefreshOutcome> | null = null;

/**
 * Snapshot-observer mode: the screenshot service loads product pages
 * purely to LOOK at them. ``?snapshot=1`` on the initial URL marks the
 * whole page session read-only for state-changing verbs, so a capture
 * can never bump a workspace's ``updated_at`` (which would make the
 * capture itself re-stale the workspace, forever), persist pane state
 * as the service user, or delete anything. Query-shaped POSTs still
 * work — pages need them to render.
 */
const SNAPSHOT_OBSERVER =
  typeof window !== "undefined" &&
  new URLSearchParams(window.location.search).get("observer") === "1";
const OBSERVER_BLOCKED_METHODS = new Set(["PATCH", "PUT", "DELETE"]);
if (SNAPSHOT_OBSERVER) {
  // A human who somehow lands on an observer URL must be able to tell
  // why nothing saves.
  console.warn(
    "Observer session: state-changing requests are disabled for this page load.",
  );
}

/** Reject state-changing verbs in observer sessions. Called by EVERY
 * fetch entry point — the app iframe bridge routes member-authored app
 * requests through the stream path, so guarding only ``apiFetch`` would
 * leave captures able to mutate through apps. */
function assertObserverAllows(method: string): void {
  if (SNAPSHOT_OBSERVER && OBSERVER_BLOCKED_METHODS.has(method)) {
    throw new ApiRequestError({
      status: 0,
      message: defineText("Observer sessions are read-only."),
    });
  }
}
export interface ApiArrayBufferResult {
  buffer: ArrayBuffer;
  headers: Headers;
  status: number;
}

const inflightArrayBufferGets = new Map<
  string,
  Promise<ApiArrayBufferResult>
>();

/** Fired when the refresh endpoint itself says the session is dead.
 *
 * Without this, an idle tab whose session expired kept every poller
 * (pending-count, broadcast, presence, admin status) firing 401s forever,
 * because nothing flipped the auth state and RequireAuth never re-ran.
 * AuthProvider listens and clears the user, which unmounts the pollers and
 * lands the person on /login with their return path preserved. */
export const SESSION_EXPIRED_EVENT = "lodge:session-expired";

/** "refused" means the refresh endpoint said the session is gone; "failed"
 * means it could not answer (a 5xx or the network), which must not log
 * anyone out. */
export type RefreshOutcome = "refreshed" | "refused" | "failed";

async function attemptRefresh(): Promise<RefreshOutcome> {
  try {
    const res = await requestApi("/auth/refresh", {
      method: "POST",
      credentials: "include",
    });
    if (res.ok) {
      return "refreshed";
    }
    // Only a definitive verdict from the refresh endpoint means the session
    // is gone. A network blip (catch below) must NOT log the user out — the
    // offline banner owns that state and the next poll retries.
    if (res.status === 401 || res.status === 403) {
      window.dispatchEvent(new Event(SESSION_EXPIRED_EVENT));
      return "refused";
    }
    return "failed";
  } catch {
    return "failed";
  }
}

/** Refreshes the session from the refresh cookie. Concurrent callers share
 * one request, so a page whose reads all meet an expired access cookie at
 * once rotates the refresh token once. */
export function refreshSession(): Promise<RefreshOutcome> {
  if (!refreshPromise) {
    refreshPromise = attemptRefresh().finally(() => {
      refreshPromise = null;
    });
  }
  return refreshPromise;
}

/**
 * Typed fetch wrapper. Auth is handled via httpOnly cookies -- the browser
 * attaches them automatically with credentials: "include".
 *
 * Offline guard: when ``navigator.onLine`` is false and the caller is
 * about to issue a non-GET (mutation), fail fast with a typed
 * ``ApiRequestError`` rather than letting the request hang on a
 * network that isn't there. The matching banner (``OfflineBanner``)
 * already explains the state to the user; the typed error lets
 * action handlers show a focused toast and the SW's read-cache
 * keeps GET responses flowing.
 */
/** Identity of a coalescable read. Two reads share one request only when
 * they would send the same request: same URL, branch and organization. A page
 * that names an organization with ``X-Tenant-Id`` must never receive the
 * answer of a concurrent read for another organization (or for none). */
function coalescedReadKey(path: string, init: RequestInit): string {
  return `${apiReadScope()}:${readIdentityKey(path, init)}`;
}

export function apiFetch<T>(path: string, init: ApiRequestInit = {}): Promise<T> {
  const method = (init.method ?? "GET").toUpperCase();
  const requestScope = apiReadScope();
  const hostManagedAuth = hasApiFetchTransport();
  const isCoalescable =
    method === "GET" &&
    init.body == null &&
    !hasApiAttemptObserver(init.signal);
  const isAuthMutation = method !== "GET" && path.startsWith("/auth/");

  const execute = async (effectiveInit: ApiRequestInit): Promise<T> => {
    const headers = apiEnvironmentHeaders(
      effectiveInit.headers,
      path,
      effectiveInit.method,
    );

    // Default Content-Type to JSON only for non-FormData bodies. The
    // browser sets its own ``multipart/form-data; boundary=…`` header
    // when fetch sees a FormData body — overriding it here would
    // strip the boundary and the server returns 422 for missing
    // file. Same logic applies to URLSearchParams / Blob bodies that
    // carry their own native content type.
    if (
      !headers.has("Content-Type") &&
      effectiveInit.body &&
      !(effectiveInit.body instanceof FormData) &&
      !(effectiveInit.body instanceof URLSearchParams) &&
      !(effectiveInit.body instanceof Blob)
    ) {
      headers.set("Content-Type", "application/json");
    }

    assertObserverAllows(method);

    if (
      method !== "GET" &&
      typeof navigator !== "undefined" &&
      "onLine" in navigator &&
      !navigator.onLine
    ) {
      throw new ApiRequestError({
        status: 0,
        message: defineText(
          "You're offline. Try again when the network returns.",
        ),
      });
    }

    const res = await requestApi(path, {
      ...effectiveInit,
      headers,
      credentials: "include",
    });

    // On 401, try a single cookie-based refresh then retry once.
    // Auth mutations are already the session-establishing/refreshing calls,
    // so preserve their endpoint-specific errors instead of masking a bad
    // password or invalid MFA code as "Session expired".
    if (res.status === 401) {
      if (isAuthMutation || hostManagedAuth) {
        return handleResponse<T>(res);
      }

      const refreshed = (await refreshSession()) === "refreshed";
      if (refreshed) {
        const retryHeaders = apiEnvironmentHeaders(
          effectiveInit.headers,
          path,
          effectiveInit.method,
        );
        if (
          !retryHeaders.has("Content-Type") &&
          effectiveInit.body &&
          !(effectiveInit.body instanceof FormData) &&
          !(effectiveInit.body instanceof URLSearchParams) &&
          !(effectiveInit.body instanceof Blob)
        ) {
          retryHeaders.set("Content-Type", "application/json");
        }
        const retry = await requestApi(path, {
          ...effectiveInit,
          headers: retryHeaders,
          credentials: "include",
        });
        return handleNetworkPreparation<T>(
          retry,
          path,
          effectiveInit,
          apiFetch,
          requestScope,
        );
      }

      // Refresh failed -- let RequireAuth handle the redirect.
      throw new ApiRequestError({
        status: 401,
        message: defineText("Session expired"),
      });
    }

    return handleNetworkPreparation<T>(
      res,
      path,
      effectiveInit,
      apiFetch,
      requestScope,
    );
  };

  if (isCoalescable) {
    return runCoalescedGet(coalescedReadKey(path, init), init.signal, (signal) =>
      execute({ ...init, signal }),
    );
  }
  return execute(init);
}

/**
 * Fetch that returns the raw streaming Response, sharing apiFetch's
 * cookie-refresh retry.
 *
 * The chat SSE endpoints used a bare `fetch`, so once the 30-minute access
 * token lapsed (a tab left open) every send returned 401. The caller threw,
 * dropped the assistant message, and left the composer idle: the operator saw
 * their message and nothing else, with no error, while the run they could not
 * see kept going server-side. Reloading appeared to "fix" it only because a
 * page load refreshes the token.
 *
 * Returns the Response so the caller can read `body` as a stream; a failed
 * refresh surfaces the 401 Response rather than throwing, so existing
 * not-ok handling still applies.
 */
export async function apiFetchStream(
  path: string,
  init: RequestInit = {},
): Promise<Response> {
  const hostManagedAuth = hasApiFetchTransport();
  assertObserverAllows((init.method ?? "GET").toUpperCase());
  const headers = apiEnvironmentHeaders(init.headers, path, init.method);
  if (
    !headers.has("Content-Type") &&
    init.body &&
    !(init.body instanceof FormData) &&
    !(init.body instanceof URLSearchParams) &&
    !(init.body instanceof Blob)
  ) {
    headers.set("Content-Type", "application/json");
  }
  const request = () =>
    requestApi(path, { ...init, headers, credentials: "include" });

  const res = await request();
  if (res.status !== 401 || hostManagedAuth) {
    return res;
  }
  const refreshed = (await refreshSession()) === "refreshed";
  if (!refreshed) {
    return res;
  }
  return request();
}

export async function apiFetchArrayBuffer(
  path: string,
  init: RequestInit = {},
): Promise<ArrayBuffer> {
  return (await apiFetchArrayBufferInternal(path, init, false)).buffer;
}

export async function apiFetchCachedArrayBuffer(
  path: string,
  init: RequestInit = {},
): Promise<ArrayBuffer> {
  return (await apiFetchArrayBufferInternal(path, init, true)).buffer;
}

export async function apiFetchCachedArrayBufferResult(
  path: string,
  init: RequestInit = {},
): Promise<ApiArrayBufferResult> {
  return apiFetchArrayBufferInternal(path, init, true);
}

async function apiFetchArrayBufferInternal(
  path: string,
  init: RequestInit,
  useCache: boolean,
): Promise<ApiArrayBufferResult> {
  const method = (init.method ?? "GET").toUpperCase();
  assertObserverAllows(method);
  const isCoalescable =
    useCache && method === "GET" && init.body == null && init.signal == null;
  const cacheKey = coalescedReadKey(path, init);
  if (isCoalescable) {
    const existing = inflightArrayBufferGets.get(cacheKey);
    if (existing) return existing;
  }

  // A view-as read never lands in, or is answered from, the persistent cache.
  const persistent = useCache && !viewedSessionKey(path);
  const promise = apiFetchArrayBufferUncached(path, init, persistent);
  if (isCoalescable) {
    inflightArrayBufferGets.set(cacheKey, promise);
    const evict = () => {
      if (inflightArrayBufferGets.get(cacheKey) === promise) {
        inflightArrayBufferGets.delete(cacheKey);
      }
    };
    promise.then(evict, evict);
  }
  return promise;
}

async function apiFetchArrayBufferUncached(
  path: string,
  init: RequestInit,
  useCache: boolean,
): Promise<ApiArrayBufferResult> {
  const hostManagedAuth = hasApiFetchTransport();
  const headers = apiEnvironmentHeaders(init.headers, path, init.method);
  const cacheRequest = arrayBufferCacheRequest(
    BASE_URL,
    path,
    getApiEnvironmentContext()?.environmentId ?? "live",
  );
  const cachedResponse = useCache
    ? await cachedArrayBufferResponse(cacheRequest)
    : null;
  const cachedEtag = cachedResponse?.headers.get("ETag");
  if (cachedEtag && !headers.has("If-None-Match")) {
    headers.set("If-None-Match", cachedEtag);
  }
  const res = await requestApi(path, {
    ...init,
    headers,
    credentials: "include",
  });

  if (res.status === 401 && !hostManagedAuth) {
    const refreshed = (await refreshSession()) === "refreshed";
    if (refreshed) {
      const retry = await requestApi(path, {
        ...init,
        headers: retryArrayBufferHeaders(
          apiEnvironmentHeaders(init.headers, path, init.method),
          cachedEtag,
        ),
        credentials: "include",
      });
      return handleCachedArrayBufferResponse(
        retry,
        cacheRequest,
        cachedResponse,
        useCache,
      );
    }
    throw new ApiRequestError({
      status: 401,
      message: defineText("Session expired"),
    });
  }

  return handleCachedArrayBufferResponse(
    res,
    cacheRequest,
    cachedResponse,
    useCache,
  );
}

async function handleCachedArrayBufferResponse(
  res: Response,
  cacheRequest: Request | null,
  cachedResponse: Response | null,
  useCache: boolean,
): Promise<ApiArrayBufferResult> {
  if (res.status === 304 && cachedResponse) {
    return {
      buffer: await cachedResponse.arrayBuffer(),
      headers: res.headers,
      status: res.status,
    };
  }
  if (res.ok && useCache && res.status === 200) {
    void storeArrayBufferResponse(cacheRequest, res.clone());
  }
  return {
    buffer: await handleArrayBufferResponse(res),
    headers: res.headers,
    status: res.status,
  };
}

function retryArrayBufferHeaders(
  initHeaders: RequestInit["headers"],
  cachedEtag: string | null | undefined,
): Headers {
  const headers = new Headers(initHeaders);
  if (cachedEtag && !headers.has("If-None-Match")) {
    headers.set("If-None-Match", cachedEtag);
  }
  return headers;
}
