/**
 * Client bootstrap: auth, base URL, timeout, and one transport shared by
 * every namespace the caller uses.
 */

import { ApiError } from "./errors.js";
import {
  createOntologyReads,
  type OntologyReads,
  type Query,
} from "./ontology.js";
import { createAccess, type Access } from "./access.js";
import type { AppWorkspaceSource } from "./app_workspace_source.js";
import { createOperations, type Operations } from "./operations.js";
import { createPipelineRuns, type PipelineRuns } from "./pipelines.js";
import { createAssetReads, type AssetReads } from "./assets.js";
import { createNetworkReads, type NetworkReads } from "./network.js";
import type {
  BinaryResponse,
  LodgeTransport,
  RequestOptions,
} from "./transport.js";
import {
  cachedToResponse,
  DEFAULT_ETAG_CACHE_SIZE,
  DEFAULT_RETRY_POLICY,
  rememberResponse,
  mayRetry,
  ResponseCache,
  retryDelayMs,
  sleep,
  type RetryPolicy,
} from "./http_resilience.js";

export interface ClientOptions {
  /**
   * Base URL the SDK sends to. Must NOT include the trailing `/api`;
   * every path is composed under it.
   *
   * This is a Lodge deployment for server-side callers. A browser app
   * points it at the caller's own backend instead, which holds the API key
   * and forwards to Lodge: a browser must never be shipped an `exk_` key,
   * since anyone who opens devtools then holds a tenant credential.
   */
  baseUrl: string;
  /**
   * API key (`exk_*`) issued via the admin panel. Sent as a
   * `Bearer` token. When omitted the SDK falls back to cookie auth
   * (only useful when running in a browser context against a
   * same-origin Lodge deployment).
   */
  apiKey?: string;
  /**
   * Custom fetch implementation. Defaults to the global `fetch`.
   * Used in tests and in environments that need a wrapped fetch
   * (rate limiting, retries, observability).
   */
  fetch?: typeof globalThis.fetch;
  /**
   * Tenant id to send as `X-Tenant-Id`. Required for admin
   * endpoints in multi-tenant SaaS deployments. Single-tenant
   * installs can leave this unset.
   */
  tenantId?: string;
  /** Project branch checkout selected for every request. */
  projectBranchId?: string;
  /**
   * Per-request timeout in milliseconds. Default 65s: longer than the
   * gateway's 60s, so the client hears the server's own answer (a retryable
   * 503 at the 55s request budget, or the gateway's 504) instead of giving up
   * on a request the server is still running. The SDK rejects with `ApiError`
   * on timeout, same shape as a 504, and never retries it.
   */
  timeoutMs?: number;
  /**
   * How a 429 or 503 carrying `Retry-After` is waited out: at most
   * `maxRetries` retries, none longer than `maxDelayMs`. Default 3 and 10s.
   */
  retry?: Partial<RetryPolicy>;
  /**
   * How many ETag-validated responses are remembered for `If-None-Match`
   * revalidation. Default 256; 0 turns revalidation off.
   */
  etagCacheSize?: number;
}

/** Shared request context used by the hand-written namespace transports. */
export interface RequestContext {
  baseUrl: string;
  apiKey: string | undefined;
  fetch: typeof globalThis.fetch;
  tenantId: string | undefined;
  projectBranchId: string | undefined;
  timeoutMs: number;
  /** Retry-After handling; defaults to `DEFAULT_RETRY_POLICY`. */
  retry?: RetryPolicy;
  /** Remembered responses for revalidation; none when absent. */
  responses?: ResponseCache;
  /** Fetch credentials mode. Default: `omit` with an API key, else `include`. */
  credentials?: RequestCredentials;
}

export interface LodgeClient {
  /** Runtime context used by low-level package helpers. */
  ctx: RequestContext;
  /**
   * Bounded ontology reads scoped to one project: the same methods App
   * Workspace code imports from `@lodge/sdk`, over HTTP. An app moves out
   * of the workspace by replacing its named imports with this object.
   */
  ontology(projectId: string): OntologyReads;
  /**
   * Operation reads and writes scoped to one project. Same module the
   * workspace sandbox binds to its host bridge.
   */
  operations(projectId: string): Operations;
  /** Lineage, citations, evidence, search, previews, avatars, files. */
  assets(projectId: string): AssetReads;
  pipelines(projectId: string): PipelineRuns;
  access(projectId: string): Access;
  /** The packed network graph. */
  network(projectId: string): NetworkReads;
  /** Download a complete App Workspace source tree for an external build. */
  getAppWorkspace(workspaceId: string): Promise<AppWorkspaceSource>;
}

/** nginx answers 504 after 60s; the 5s margin covers the network around it. */
const DEFAULT_TIMEOUT_MS = 65_000;

/**
 * The request context every client builds on: base URL, bound fetch, timeout,
 * Retry-After policy and the ETag cache. `caller` names the function in errors.
 */
export function createRequestContext(
  opts: ClientOptions & { credentials?: RequestCredentials },
  caller: string,
): RequestContext {
  if (!opts.baseUrl) {
    throw new Error(`${caller}: baseUrl is required`);
  }
  // Native browser fetch validates its receiver. Bind both the default and an
  // explicitly supplied native fetch so storing it on RequestContext cannot
  // turn `ctx.fetch(...)` into an illegal invocation.
  const fetchImpl = (opts.fetch ?? globalThis.fetch)?.bind(globalThis);
  if (!fetchImpl) {
    throw new Error(
      `${caller}: no fetch implementation available — pass opts.fetch in non-browser environments without a global fetch.`,
    );
  }
  return {
    // Strip trailing slashes so request path composition stays predictable.
    baseUrl: opts.baseUrl.replace(/\/+$/, ""),
    apiKey: opts.apiKey,
    fetch: fetchImpl,
    tenantId: opts.tenantId,
    projectBranchId: opts.projectBranchId,
    timeoutMs: opts.timeoutMs ?? DEFAULT_TIMEOUT_MS,
    retry: { ...DEFAULT_RETRY_POLICY, ...opts.retry },
    responses: new ResponseCache(opts.etagCacheSize ?? DEFAULT_ETAG_CACHE_SIZE),
    credentials: opts.credentials,
  };
}

export function createClient(opts: ClientOptions): LodgeClient {
  const ctx = createRequestContext(opts, "createClient");

  /**
   * One transport shared by every namespace. The shared modules are written
   * against this interface and against the host bridge identically, which is
   * what lets workspace app code move out of Lodge unchanged.
   */
  const transport: LodgeTransport = {
    delete: (path, query) =>
      request(ctx, { method: "DELETE", path: `/api${path}`, query }),
    uploadPart: (path, file, sha256) =>
      request(ctx, {
        method: "PUT",
        path: `/api${path}`,
        body: file,
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Lodge-SHA256": sha256,
        },
      }),
    get: (path: string, query: Query) =>
      request<unknown>(ctx, { method: "GET", path: `/api${path}`, query }),
    post: (
      path: string,
      query: Query,
      body: unknown,
      options?: RequestOptions,
    ) =>
      request<unknown>(ctx, {
        method: "POST",
        path: `/api${path}`,
        query,
        body,
        ownRetry: options?.ownRetry === true,
        repeatable: options?.read === true || options?.idempotencyKey != null,
        headers: {
          ...(options?.folderId
            ? { "X-Lodge-Library-Folder": options.folderId }
            : {}),
          ...(options?.idempotencyKey
            ? { "Idempotency-Key": options.idempotencyKey }
            : {}),
        },
      }),
    patch: (path: string, query: Query, body: unknown) =>
      request<unknown>(ctx, {
        method: "PATCH",
        path: `/api${path}`,
        query,
        body,
      }),
    getBinary: (path: string, query: Query) =>
      requestBinary(ctx, `/api${path}`, query),
    upload: (
      path: string,
      file: Blob,
      filename: string,
      fields?: Record<string, string>,
    ) => {
      const body = new FormData();
      for (const [name, value] of Object.entries(fields ?? {}))
        body.append(name, value);
      body.append("file", file, filename);
      return request<unknown>(ctx, {
        method: "POST",
        path: `/api${path}`,
        body,
      });
    },
  };

  return {
    ctx,
    ontology(projectId: string) {
      return createOntologyReads(transport, projectId);
    },
    operations(projectId: string) {
      return createOperations(transport, projectId);
    },
    pipelines: (projectId: string) => createPipelineRuns(transport, projectId),
    access: (projectId: string) => createAccess(transport, projectId),
    assets: (projectId: string) => createAssetReads(transport, projectId),
    network: (projectId: string) => createNetworkReads(transport, projectId),
    getAppWorkspace(workspaceId: string) {
      if (
        !/^[0-9a-f]{8}-[0-9a-f]{4}-[1-8][0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/i.test(
          workspaceId,
        )
      ) {
        throw new Error("getAppWorkspace: workspaceId must be a UUID");
      }
      return request<AppWorkspaceSource>(ctx, {
        method: "GET",
        path: `/api/app-workspaces/${encodeURIComponent(workspaceId)}`,
      });
    },
  };
}

/**
 * Internal: everything both request shapes share -- URL composition, auth,
 * credentials, the timeout that surfaces as a 504, `If-None-Match`
 * revalidation, and waiting out a 429/503 that names `Retry-After` when the
 * request is safe to repeat (see http_resilience `mayRetry`).
 *
 * Kept in one place deliberately: the binary path is the one a change to auth
 * or timeouts would otherwise be forgotten in.
 */
async function send(
  ctx: RequestContext,
  init: {
    method: string;
    path: string;
    query?: Record<string, string | number | boolean | string[] | undefined>;
    headers: Record<string, string>;
    body?: string | FormData | Blob;
    /** The caller retries refusals itself (summary reads). */
    ownRetry?: boolean;
    /** Safe to repeat after a 503: a POST that only reads, or a deduplicated key. */
    repeatable?: boolean;
  },
): Promise<Response> {
  const url = composeUrl(ctx, init.path, init.query);
  const responses = ctx.responses;
  const cacheKey =
    responses?.enabled &&
    !(init.body instanceof FormData) &&
    !(init.body instanceof Blob)
      ? `${init.method} ${url} ${init.headers.Accept ?? ""} ${init.body ?? ""}`
      : null;
  const cached = cacheKey ? responses?.get(cacheKey) : undefined;
  const headers = cached
    ? { ...init.headers, "If-None-Match": cached.etag }
    : init.headers;
  const policy = ctx.retry ?? DEFAULT_RETRY_POLICY;
  for (let attempt = 1; ; attempt++) {
    const res = await sendOnce(ctx, { ...init, headers }, url);
    const delay =
      mayRetry(res.status, init) && !init.ownRetry
        ? retryDelayMs(policy, res.headers.get("retry-after"), attempt)
        : null;
    if (delay !== null) {
      await res.body?.cancel();
      await sleep(delay);
      continue;
    }
    if (res.status === 304 && cached) return cachedToResponse(cached);
    if (cacheKey && responses) {
      const entry = await rememberResponse(res);
      if (entry) responses.set(cacheKey, entry);
    }
    return res;
  }
}

function composeUrl(
  ctx: RequestContext,
  path: string,
  query?: Record<string, string | number | boolean | string[] | undefined>,
): string {
  const url = new URL(`${ctx.baseUrl}${path}`);
  if (query) {
    for (const [k, v] of Object.entries(query)) {
      if (v === undefined || v === null) continue;
      for (const item of Array.isArray(v) ? v : [v]) {
        url.searchParams.append(k, String(item));
      }
    }
  }
  return url.toString();
}

async function sendOnce(
  ctx: RequestContext,
  init: {
    method: string;
    path: string;
    headers: Record<string, string>;
    body?: string | FormData | Blob;
  },
  url: string,
): Promise<Response> {
  const headers = { ...init.headers };
  if (ctx.apiKey) headers.Authorization = `Bearer ${ctx.apiKey}`;
  if (ctx.tenantId) headers["X-Tenant-Id"] = ctx.tenantId;
  if (ctx.projectBranchId) {
    headers["X-Lodge-Branch-Id"] = ctx.projectBranchId;
  }

  const controller = new AbortController();
  const timeoutId = setTimeout(() => controller.abort(), ctx.timeoutMs);
  try {
    return await ctx.fetch(url, {
      method: init.method,
      headers,
      body: init.body,
      signal: controller.signal,
      credentials: ctx.credentials ?? (ctx.apiKey ? "omit" : "include"),
    });
  } catch (err) {
    if (err instanceof Error && err.name === "AbortError") {
      throw new ApiError(
        504,
        `Request to ${init.method} ${init.path} timed out after ${ctx.timeoutMs}ms`,
        null,
      );
    }
    throw err;
  } finally {
    clearTimeout(timeoutId);
  }
}

/**
 * Internal: low-level request helper consumed by the package namespaces.
 * Composes the URL, attaches auth headers, runs the
 * timeout, and surfaces `ApiError` on non-2xx responses. Stable
 * shape so the generator's templates can target it.
 */
export async function request<T>(
  ctx: RequestContext,
  init: {
    method: string;
    path: string;
    query?: Record<string, string | number | boolean | string[] | undefined>;
    body?: unknown;
    headers?: Record<string, string>;
    ownRetry?: boolean;
    repeatable?: boolean;
  },
): Promise<T> {
  const headers: Record<string, string> = {
    Accept: "application/json",
    ...(init.headers ?? {}),
  };
  let body: string | FormData | Blob | undefined;
  if (init.body instanceof FormData || init.body instanceof Blob) {
    // fetch sets the multipart boundary itself.
    body = init.body;
  } else if (init.body !== undefined) {
    headers["Content-Type"] = "application/json";
    body = JSON.stringify(init.body);
  }
  const res = await send(ctx, {
    method: init.method,
    path: init.path,
    query: init.query,
    headers,
    body,
    ownRetry: init.ownRetry,
    repeatable: init.repeatable,
  });

  // 204 No Content: surface as undefined so callers awaiting
  // `delete()` don't have to special-case the empty body.
  if (res.status === 204) {
    return undefined as T;
  }

  let parsed: unknown = null;
  const contentType = res.headers.get("content-type") ?? "";
  if (contentType.includes("application/json")) {
    try {
      parsed = await res.json();
    } catch {
      parsed = null;
    }
  } else {
    parsed = await res.text();
  }

  if (!res.ok) {
    throw new ApiError(
      res.status,
      `${init.method} ${init.path} -> ${res.status}`,
      parsed,
      res.headers.get("retry-after"),
    );
  }
  if (init.path.startsWith("/api/transforms")) {
    // Lodge saved it anyway, so nothing else would tell the author.
    const warnings = (parsed as { warnings?: unknown } | null)?.warnings;
    if (Array.isArray(warnings))
      for (const message of warnings) console.warn(`[lodge] ${message}`);
  }
  return parsed as T;
}

/**
 * Internal: the byte-valued read behind `transport.getBinary`.
 *
 * Unlike `request`, this resolves rather than throws for the statuses that
 * are ordinary answers on these routes -- 202 while a projection builds, 404
 * for an entity with no avatar, 304 against a caller's ETag -- and leaves the
 * module to decide what they mean. Every other non-2xx is still an
 * `ApiError`, with the body decoded as text so the message is readable.
 */
const BINARY_CONTROL_STATUSES = new Set([202, 304, 404]);

export async function requestBinary(
  ctx: RequestContext,
  path: string,
  query?: Record<string, string | number | boolean | string[] | undefined>,
): Promise<BinaryResponse> {
  const res = await send(ctx, {
    method: "GET",
    path,
    query,
    headers: { Accept: "application/octet-stream" },
  });

  const buffer =
    res.status === 304 ? new ArrayBuffer(0) : await res.arrayBuffer();

  if (!res.ok && !BINARY_CONTROL_STATUSES.has(res.status)) {
    let detail: unknown = null;
    try {
      detail = new TextDecoder().decode(buffer);
    } catch {
      detail = null;
    }
    throw new ApiError(
      res.status,
      `GET ${path} -> ${res.status}`,
      detail,
      res.headers.get("retry-after"),
    );
  }

  const headerEntries: Record<string, string | null> = {};
  res.headers.forEach((value, key) => {
    headerEntries[key.toLowerCase()] = value;
  });

  return {
    status: res.status,
    buffer,
    contentType: res.headers.get("content-type") ?? "",
    headers: headerEntries,
  };
}
