import { CURRENT_PROJECT } from "../../../../sdks/typescript/src/ontology";
import { parseViewer } from "../../../../sdks/typescript/src/viewer";
import { handleArrayBufferResponse, handleResponse } from "@/api/response";
import { BASE_URL } from "@/api/client";
import {
  AppApiJsonBuffer,
  invalid as refuse,
  isRawJsonApiRequest,
  queryParams,
} from "./appApiProxyBridge";
import type { AppRpcDispatcher } from "./appDataBridge";
import {
  dispatchAppNetworkEmbedRpc,
  type AppEmbeddedNetworkHost,
} from "./appEmbeddedNetwork";
import type { AppRpcRequest } from "./appPreviewProtocol";
import { canonicalJson } from "./appRpcReadCache";
import { parseAppRuntimeContext } from "./appRuntimeContext";
import { publicRouteTable, type PublicAppRoute } from "./publicAppRoutes";
import {
  PUBLIC_EMBED_PROJECT,
  bodyWithProject,
  namedSourceProject,
} from "./publicAppSourceProject";
import { AppApiFailureError, appApiFailure } from "./appApiErrors";
import { observePublicOperation } from "./publicAppReviewRequest";
import {
  dispatchPublicAppFetch,
  dispatchPublicAppUpload,
  publicApiRequestObject,
} from "./publicAppUploadBridge";

export type { PublicAppRoute } from "./publicAppRoutes";
export { publicFrameFetch } from "./publicAppFrameFetch";

/**
 * The data bridge of a published app's public host.
 *
 * It speaks the same RPC protocol the app SDK uses inside App Workspace, so
 * apps run unchanged. Read routes and authenticated operation routes are
 * distinct transport metadata under `/api/public-apps/{token}`; the server
 * applies the viewer's existing permissions to every request.
 * For an app whose users sign in with the owner's accounts it attaches the
 * user's token (which the app frame never sees) and, when the server refuses
 * it, asks the page for a fresh one and retries once. Embedded network panes
 * are mounted through the page's `networkHost`, and their frames read through
 * `createPublicAppTransport` too. Operations, uploads, videos, allowlisted
 * fetches, and app-approved pipelines use only the first-party Lodge exchange,
 * never a publisher's IdP token. Mutations retain their method/body and are
 * never replayed. Capabilities remain unavailable through this transport.
 */

/** The project an embedded pane's frame is told it reads in a published app.
 *  Never sent: the public bridge drops every project from paths and queries,
 *  and the server reads the publication's. */
export { PUBLIC_EMBED_PROJECT };

/** The refusal code a public app gets for the Outbox, which it does not offer. */
export const OUTBOX_UNAVAILABLE_IN_PUBLIC_APP = "outbox_unavailable_in_public_app";

/** Longest `q` sent when rewriting a read-only POST as a cacheable GET.
 *  nginx's default `large_client_header_buffers` caps request lines and HTTP/2
 *  header blocks at 8 KiB (killing oversized HTTP/2 streams with GOAWAY, which
 *  browsers surface as `Failed to fetch`, and HTTP/1.1 with 414), and
 *  uvicorn/h11 caps combined request line + headers at 16 KiB. Keeping `q` at
 *  4 KiB leaves headroom for the path, query params and headers; larger reads
 *  stay POST with a JSON body. */
export const MAX_QUERY_BODY_CHARS = 4_096;
const MAX_BODY_BYTES = 128 * 1024;
const GUEST_ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/;
export const VISITOR_HEADER = "X-Lodge-Visitor";

export function base64UrlEncode(text: string): string {
  const bytes = new TextEncoder().encode(text);
  let binary = "";
  for (const byte of bytes) binary += String.fromCharCode(byte);
  return btoa(binary)
    .replace(/\+/g, "-")
    .replace(/\//g, "_")
    .replace(/=+$/, "");
}

/** The signed-in user's token, for an app whose users sign in. */
export interface PublicAppCredentials {
  current: () => string | null;
  /** Ends a Lodge-issued guest session; absent when the user's sign-in is the owner's. */
  signOut?: () => Promise<void>;
  /** A fresh token after the server refused one, or null once signed out. */
  refresh: () => Promise<string | null>;
}

/** Writer credentials come only from the ordinary Lodge-session exchange. */
export interface PublicAppOperationCredentials {
  acquire: () => Promise<string | null>;
  invalidate: () => void;
}

/** One request to a public route, with the user's token when the app has one. */
export interface PublicAppTransport {
  publicationPrefix?: string;
  /** The public routes, keyed by the signed-in paths they serve. */
  routes: ReturnType<typeof publicRouteTable>;
  operationRoutes: ReturnType<typeof publicRouteTable>;
  /** Read the public path; only a declared read may renew and retry once. */
  send: (path: string, init: RequestInit, readOnly?: boolean) => Promise<Response>;
  sendOperation: (path: string, init: RequestInit, request?: unknown) => Promise<Response>;
}

/** An administrator viewing the app as someone, read only.
 *
 * Its headers go on every request, so the server answers as the viewed
 * person, and every action is refused here with ``readOnlyMessage``. */
export interface PublicAppViewing {
  headers: Record<string, string>;
  readOnlyMessage: string;
}

export function createPublicAppTransport({
  token,
  routes,
  visitorId,
  credentials,
  operationRoutes = [],
  operationCredentials,
  onSignInRequired,
  onOperationApprovalRequired,
  fetchImpl = (input, init) => fetch(input, init),
  viewing = null,
}: {
  token: string;
  routes: readonly PublicAppRoute[];
  visitorId: string | null;
  credentials?: PublicAppCredentials;
  operationRoutes?: readonly PublicAppRoute[];
  operationCredentials?: PublicAppOperationCredentials;
  onSignInRequired?: () => void;
  onOperationApprovalRequired?: (runId: string) => void;
  fetchImpl?: typeof fetch;
  viewing?: PublicAppViewing | null;
}): PublicAppTransport {
  const prefix = `${BASE_URL}/public-apps/${encodeURIComponent(token)}`;
  const baseHeaders: Record<string, string> = {
    Accept: "application/json",
    ...viewing?.headers,
  };
  if (visitorId) baseHeaders[VISITOR_HEADER] = visitorId;

  function withToken(init: RequestInit, bearer: string | null): RequestInit {
    const own =
      init.headers instanceof Headers
        ? Object.fromEntries(init.headers.entries())
        : ((init.headers as Record<string, string> | undefined) ?? {});
    const headers: Record<string, string> = { ...baseHeaders, ...own };
    if (bearer) headers.Authorization = `Bearer ${bearer}`;
    return { ...init, headers, credentials: "omit" };
  }

  return {
    publicationPrefix: prefix,
    routes: publicRouteTable(routes),
    operationRoutes: publicRouteTable(operationRoutes),
    async send(path, init, readOnly = !init.method || init.method === "GET") {
      const url = `${prefix}${path}`;
      const response = await fetchImpl(url, withToken(init, credentials?.current() ?? null));
      if (response.status !== 401 || !credentials || !readOnly) return response;
      const fresh = await credentials.refresh();
      if (!fresh) refuse("Sign in again to keep using this app.");
      const retried = await fetchImpl(url, withToken(init, fresh));
      if (retried.status === 401) refuse("Sign in again to keep using this app.");
      return retried;
    },
    async sendOperation(path, init, request) {
      init.signal?.throwIfAborted();
      if (viewing) {
        throw new AppApiFailureError(viewing.readOnlyMessage, {
          status: 403, code: "view_as_read_only", reportAsPreviewError: false,
        });
      }
      const bearer = await operationCredentials?.acquire();
      init.signal?.throwIfAborted();
      if (!bearer) {
        onSignInRequired?.();
        throw new AppApiFailureError("Sign in to Lodge to run this action.", {
          status: 401, code: "sign_in_required", reportAsPreviewError: false,
        });
      }
      const response = await fetchImpl(`${prefix}${path}`,
        withToken({ ...init, cache: "no-store" }, bearer));
      if (response.status === 401) {
        operationCredentials?.invalidate();
        onSignInRequired?.();
      }
      await observePublicOperation(response, request, onOperationApprovalRequired);
      return response;
    },
  };
}

/** The signed-in path an SDK request names, as the route table keys it. */
function signedInPath(path: unknown, operation: string): string {
  if (typeof path !== "string" || path.length > 600 || /[?#]/.test(path)) {
    refuse(`${operation} path is not valid.`);
  }
  return path;
}

/** The control statuses a byte read answers rather than throws (as in the workspace). */
const BINARY_CONTROL_STATUSES = new Set([202, 304, 404]);
const EXPOSED_BINARY_HEADERS = [
  "content-type",
  "etag",
  "x-lodge-network-graph-projection-status",
  "x-lodge-network-graph-current-signature",
] as const;

function exposedHeaders(headers: Headers): Record<string, string | null> {
  return Object.fromEntries(
    EXPOSED_BINARY_HEADERS.map((name) => [name, headers.get(name)]),
  );
}

export function createPublicAppDispatcher({
  token,
  routes,
  visitorId,
  credentials,
  operationRoutes,
  operationCredentials,
  onSignInRequired,
  onOperationApprovalRequired,
  networkHost,
  fetchImpl,
  viewing = null,
}: {
  token: string;
  routes: readonly PublicAppRoute[];
  visitorId: string | null;
  credentials?: PublicAppCredentials;
  operationRoutes?: readonly PublicAppRoute[];
  operationCredentials?: PublicAppOperationCredentials;
  onSignInRequired?: () => void;
  onOperationApprovalRequired?: (runId: string) => void;
  /** Where the app's embedded network panes mount; without one they are refused. */
  networkHost?: AppEmbeddedNetworkHost;
  fetchImpl?: typeof fetch;
  viewing?: PublicAppViewing | null;
}): AppRpcDispatcher {
  const transport = createPublicAppTransport({
    token,
    routes,
    visitorId,
    credentials,
    operationRoutes,
    operationCredentials,
    onSignInRequired,
    onOperationApprovalRequired,
    fetchImpl,
    viewing,
  });
  const table = transport.routes;

  async function viewer(rawArgs: unknown, signal: AbortSignal): Promise<unknown> {
    if (
      rawArgs !== undefined &&
      (typeof rawArgs !== "object" || rawArgs === null || Object.keys(rawArgs).length)
    ) {
      refuse("getViewer takes no options.");
    }
    const response = await transport.send("/viewer", { signal });
    return parseViewer(
      await handleResponse<Parameters<typeof parseViewer>[0]>(response),
    );
  }

  /** A signed-in guardian consents for, or withdraws consent for, a minor. */
  async function guardianConsent(rawArgs: unknown, signal: AbortSignal): Promise<null> {
    const args = rawArgs as { minorGuestId?: unknown; consent?: unknown } | null;
    if (
      !args ||
      typeof args !== "object" ||
      Object.keys(args).some((key) => key !== "minorGuestId" && key !== "consent") ||
      typeof args.consent !== "boolean" ||
      typeof args.minorGuestId !== "string" ||
      !GUEST_ID.test(args.minorGuestId)
    ) {
      refuse("setGuardianConsent takes a minor's guest id and true or false.");
    }
    const minor = args.minorGuestId as string;
    const response = await transport.send(
      args.consent
        ? "/guardian/consents"
        : `/guardian/consents/${encodeURIComponent(minor)}/revoke`,
      {
        method: "POST",
        signal,
        ...(args.consent
          ? {
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ minor_guest_id: minor }),
            }
          : {}),
      },
    );
    if (!response.ok) await handleResponse<never>(response);
    return null;
  }

  async function api(rawArgs: unknown, signal: AbortSignal): Promise<unknown> {
    const request = publicApiRequestObject(rawArgs);
    const method =
      request.method == null || request.method === "GET"
        ? "GET"
        : request.method === "POST"
          ? "POST"
          : request.method === "PATCH"
            ? "PATCH"
            : request.method === "DELETE"
              ? "DELETE"
              : refuse("api method must be GET, POST, PATCH, or DELETE.");
    const path = signedInPath(request.path, "api");
    const operationPath = transport.operationRoutes.resolve(method, path);
    const isOperation = operationPath !== null;
    const publicPath = operationPath ?? (method === "DELETE" ? null : table.resolve(method, path));
    if (publicPath === null) {
      refuse(`This read is not available in a public app: ${method} ${path}`);
    }
    // The publication's own project is the server's default; a source project it
    // reads travels as `project_id`.
    const params = queryParams(CURRENT_PROJECT, request.query);
    params.delete("project_id");
    const source = isOperation ? null : namedSourceProject(table, method, path, request.query);
    if (source !== null) params.set("project_id", source);
    const raw = isRawJsonApiRequest("api", request);
    const extraHeaders: Record<string, string> = {};
    if (typeof request.folderId === "string") {
      extraHeaders["X-Lodge-Library-Folder"] = request.folderId;
    }
    if (typeof request.idempotencyKey === "string") {
      extraHeaders["Idempotency-Key"] = request.idempotencyKey;
    }
    let init: RequestInit = { signal };
    if (method === "GET" || method === "DELETE") {
      if (request.body !== undefined) {
        refuse(`api ${method} requests cannot carry a body.`);
      }
      if (method === "DELETE") init = { ...init, method };
    } else {
      const body = canonicalJson(isOperation ? (request.body ?? {}) : bodyWithProject(request.body ?? {}));
      if (new TextEncoder().encode(body).byteLength > MAX_BODY_BYTES) {
        refuse("api body is too large.");
      }
      const encoded = base64UrlEncode(body);
      if (!isOperation && encoded.length <= MAX_QUERY_BODY_CHARS && table.servesGet(path)) {
        // The cacheable form of the same read: browsers and CDNs key on the URL.
        params.set("q", encoded);
      } else {
        init = {
          ...init,
          method,
          headers: { "Content-Type": "application/json", ...extraHeaders },
          body,
        };
      }
    }
    if (method === "POST" && path === "/ontology/operation-runs") {
      if (!request.body || typeof request.body !== "object" || Array.isArray(request.body)) {
        refuse("api body must be an object.");
      }
      for (const field of ["proposed_by_kind", "source_refs"]) {
        if (field in request.body) refuse(`api body may not set ${field}.`);
      }
    }
    const response = isOperation
      ? await transport.sendOperation(`${publicPath}?${params}`, init, request)
      : await transport.send(`${publicPath}?${params}`, init, true);
    if (isOperation) {
      try { return await handleResponse<unknown>(response); }
      catch (error) { throw appApiFailure(error); }
    }
    return raw
      ? new AppApiJsonBuffer(await handleArrayBufferResponse(response))
      : handleResponse<unknown>(response);
  }

  async function apiBinary(rawArgs: unknown, signal: AbortSignal): Promise<unknown> {
    if (!rawArgs || typeof rawArgs !== "object" || Array.isArray(rawArgs)) {
      refuse("apiBinary requests must be an object.");
    }
    const request = rawArgs as Record<string, unknown>;
    for (const key of Object.keys(request)) {
      if (!["path", "query"].includes(key)) refuse(`Unknown apiBinary option: ${key}`);
    }
    const path = signedInPath(request.path, "apiBinary");
    const operationPath = transport.operationRoutes.resolve("GET", path);
    const isOperation = operationPath !== null;
    const publicPath = operationPath ?? table.resolve("GET", path);
    if (publicPath === null) refuse(`This read is not available in a public app: GET ${path}`);
    const params = queryParams(CURRENT_PROJECT, request.query);
    params.delete("project_id");
    const source = isOperation ? null : namedSourceProject(table, "GET", path, request.query);
    if (source !== null) params.set("project_id", source);
    const init: RequestInit = { signal, headers: { Accept: "*/*" } };
    const response = isOperation
      ? await transport.sendOperation(`${publicPath}?${params}`, init)
      : await transport.send(`${publicPath}?${params}`, init);
    if (!response.ok && !BINARY_CONTROL_STATUSES.has(response.status)) {
      try { await handleResponse<never>(response); }
      catch (error) { throw isOperation ? appApiFailure(error) : error; }
    }
    return {
      status: response.status,
      buffer: response.status === 404 ? new ArrayBuffer(0) : await response.arrayBuffer(),
      contentType: response.status === 404 ? "" : (response.headers.get("content-type") ?? ""),
      headers: exposedHeaders(response.headers),
    };
  }

  return async (request: AppRpcRequest, signal: AbortSignal) => {
    switch (request.method) {
      case "refreshData":
        return null;
      case "publishContext":
        // Validated as in the workspace; a public host has no shell to tell.
        parseAppRuntimeContext(request.args);
        return null;
      case "api":
        return api(request.args, signal);
      case "apiBinary":
        return apiBinary(request.args, signal);
      case "viewer":
        return viewer(request.args, signal);
      case "guardianConsent":
        return guardianConsent(request.args, signal);
      case "signOut":
        if (!credentials?.signOut) {
          return refuse("This app signs its users out with its own sign-in.");
        }
        await credentials.signOut();
        return null;
      case "apiUpload":
        return dispatchPublicAppUpload(transport, request.args, signal);
      case "fetch":
        return dispatchPublicAppFetch(transport, request.args, signal);
      case "capabilities":
      case "describe":
      case "call":
        return refuse("Capabilities are not available in a public app.");
      case "getOutbox":
      case "updateOutbox":
        // The Outbox answers only signed-in Lodge people. An app detects
        // this code and says where sending works, so it is not a preview error.
        throw new AppApiFailureError(
          "The email Outbox works only when the app is opened inside Lodge.",
          {
            status: 403,
            code: OUTBOX_UNAVAILABLE_IN_PUBLIC_APP,
            reportAsPreviewError: false,
          },
        );
      default:
        if (request.method.startsWith("networkEmbed")) {
          if (!networkHost) {
            return refuse("Embedded networks are not available on this page.");
          }
          return dispatchAppNetworkEmbedRpc(request.method, request.args, networkHost);
        }
        return refuse(`Unsupported SDK method: ${request.method}`);
    }
  };
}

const VISITOR_STORAGE_KEY = "lodge.public-app-visitor";

/** An anonymous id that lets the server share capacity fairly between
 *  visitors behind one address. Random, per browser, and never a credential. */
export function publicAppVisitorId(): string | null {
  try {
    const stored = window.localStorage.getItem(VISITOR_STORAGE_KEY);
    if (stored && /^[A-Za-z0-9_-]{16,64}$/.test(stored)) return stored;
    const created = crypto.randomUUID().replace(/-/g, "");
    window.localStorage.setItem(VISITOR_STORAGE_KEY, created);
    return created;
  } catch {
    // Storage can be blocked; the server then shares capacity by address.
    return null;
  }
}

export function isPublicAppToken(value: string | undefined): value is string {
  return typeof value === "string" && /^exapp_[0-9a-f]{48}$/.test(value);
}
