/**
 * A client for your own app's frontend: read a project through an app
 * registered in Lodge (Apps & API access), as your app's signed-in user.
 *
 *     const lodge = createLodgeClient({
 *       baseUrl: "https://lodge.example.com",
 *       appId: "lapp_...",
 *       getToken: async () =>
 *         (await supabase.auth.getSession()).data.session?.access_token ?? null,
 *     });
 *     const page = await lodge.ontology.listEntities({ entityType: "athlete" });
 *     const viewer = await lodge.getViewer();
 *
 * `appId` is the app's public id (`lapp_...`), safe to ship in browser code;
 * a hosted app's link token (`exapp_...`) works too. `getToken` returns the
 * user's token from your identity provider (Supabase, Auth0, Clerk, Firebase,
 * Cognito, your own backend); it is never a Lodge API key, and no cookie is
 * ever sent. When Lodge refuses a token (it expired), the client asks
 * `getToken({ forceRefresh: true })` once and retries once. Reads revalidate
 * with ETags and wait out a 429 or 503 that names `Retry-After`, as
 * `createClient` does.
 *
 * The ontology reads are the same module App Workspace apps import from
 * `@lodge/sdk`, limited to the reads a public app may make (entity search,
 * for one, is a network read).
 */

import { createRequestContext, request, type RequestContext } from "./client.js";
import { ApiError } from "./errors.js";
import type { RetryPolicy } from "./http_resilience.js";
import { CURRENT_PROJECT, createOntologyReads, type OntologyReads, type Query } from "./ontology.js";
import type { ReadTransport, RequestOptions } from "./transport.js";
import { parseViewer, type Viewer } from "./viewer.js";

export interface GetTokenContext {
  /** True after Lodge refused the last token: return a fresh one. */
  forceRefresh: boolean;
}

export type GetToken = (
  context: GetTokenContext,
) => Promise<string | null | undefined> | string | null | undefined;

export interface LodgeAppClientOptions {
  /** The Lodge deployment, without `/api`. */
  baseUrl: string;
  /** The app's public id (`lapp_...`), or a hosted app's link (`exapp_...`). */
  appId: string;
  /** The signed-in user's token from your identity provider; omit for an anonymous app. */
  getToken?: GetToken;
  fetch?: typeof globalThis.fetch;
  /** Per-request timeout in milliseconds. Default 65s, past the gateway's 60s. */
  timeoutMs?: number;
  retry?: Partial<RetryPolicy>;
  /** ETag-validated responses remembered for revalidation. Default 256; 0 turns it off. */
  etagCacheSize?: number;
}

export type { Viewer } from "./viewer.js";

export interface LodgeAppClient {
  ctx: RequestContext;
  /** Bounded ontology reads of the app's project. */
  ontology: OntologyReads;
  /**
   * The same reads of a source project this app was approved for (see
   * `sources()`). Naming any other project is answered with 404, exactly as a
   * project that does not exist is.
   */
  ontologyOf(projectId: string): OntologyReads;
  /**
   * The other projects this app reads: the ids their owners approved for it.
   * Empty when it declares none or none is approved yet.
   */
  sources(): Promise<string[]>;
  /**
   * The signed-in person, the data keys they hold, the records that represent
   * them (`linkedRecords`, every one they may read) and which declared tiles
   * are theirs, or `{ signedIn: false, linkedRecords: [] }`.
   */
  getViewer(): Promise<Viewer>;
  /** A signed-in guardian consents for, or withdraws consent for, a minor they are a guardian of. */
  setGuardianConsent(minorGuestId: string, consent: boolean): Promise<void>;
}

const APP_ID = /^(?:lapp_[0-9a-f]{32}|exapp_[0-9a-f]{48})$/;
const PROJECT_ONTOLOGY = /^\/projects\/([^/]+)\/ontology\/(.*)$/;
const PROJECT_ID =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** The public route a shared-module read maps to, or an error for any other.
 *  The public path is the signed-in path without its project; the app reads
 *  its own project unless the request names a source project it was approved
 *  for (see `projectOf`). */
export function publicAppPath(appId: string, path: string): string {
  const base = `/api/public-apps/${encodeURIComponent(appId)}`;
  const inProject = PROJECT_ONTOLOGY.exec(path);
  if (inProject) {
    return `${base}/ontology/${inProject[2]}`;
  }
  if (path.startsWith("/ontology/") || path.startsWith("/network/")) {
    return `${base}${path}`;
  }
  throw new Error(
    `${path} is not available to an app; apps read the ontology and network only.`,
  );
}

/** The source project a request names, in its path or its query; the app's own is never named. */
export function projectOf(path: string, query: Query | undefined): string | null {
  const named = PROJECT_ONTOLOGY.exec(path)?.[1] ?? query?.project_id;
  return typeof named === "string" && PROJECT_ID.test(named) ? named : null;
}

/** The query as the public route takes it: the named source project, or none. */
function publicQuery(path: string, query: Query | undefined): Query {
  const { project_id: _project, ...rest } = query ?? {};
  const source = projectOf(path, query);
  return source === null ? rest : { ...rest, project_id: source };
}

export function createLodgeClient(opts: LodgeAppClientOptions): LodgeAppClient {
  if (!APP_ID.test(opts.appId)) {
    throw new Error("createLodgeClient: appId must be an app id (lapp_...) or a link (exapp_...)");
  }
  // The user's token is the only credential; cookies never ride along.
  const ctx = createRequestContext(
    {
      baseUrl: opts.baseUrl,
      fetch: opts.fetch,
      timeoutMs: opts.timeoutMs,
      retry: opts.retry,
      etagCacheSize: opts.etagCacheSize,
      credentials: "omit",
    },
    "createLodgeClient",
  );

  async function token(forceRefresh: boolean): Promise<string | null> {
    if (!opts.getToken) return null;
    return (await opts.getToken({ forceRefresh })) || null;
  }

  async function call<T>(init: {
    method: string;
    path: string;
    query?: Query;
    body?: unknown;
    ownRetry?: boolean;
    repeatable?: boolean;
  }): Promise<T> {
    const send = (bearer: string | null) =>
      request<T>(ctx, {
        ...init,
        headers: bearer ? { Authorization: `Bearer ${bearer}` } : {},
      });
    try {
      return await send(await token(false));
    } catch (error) {
      if (!(error instanceof ApiError) || error.status !== 401 || !opts.getToken) throw error;
      const fresh = await token(true);
      if (!fresh) throw error;
      return send(fresh);
    }
  }

  const transport: ReadTransport = {
    get: (path, query) =>
      call({ method: "GET", path: publicAppPath(opts.appId, path), query: publicQuery(path, query) }),
    post: (path, query, body, options?: RequestOptions) =>
      call({
        method: "POST",
        path: publicAppPath(opts.appId, path),
        query: publicQuery(path, query),
        body,
        ownRetry: options?.ownRetry === true,
        // A public app's transport only reads: every POST here is a read.
        repeatable: true,
      }),
  };

  async function getViewer(): Promise<Viewer> {
    return parseViewer(
      await call<Parameters<typeof parseViewer>[0]>({
        method: "GET",
        path: `/api/public-apps/${encodeURIComponent(opts.appId)}/viewer`,
      }),
    );
  }

  return {
    ctx,
    ontology: createOntologyReads(transport, CURRENT_PROJECT),
    ontologyOf(projectId) {
      if (projectId !== CURRENT_PROJECT && !PROJECT_ID.test(projectId)) {
        throw new Error("ontologyOf: projectId must be a project id.");
      }
      return createOntologyReads(transport, projectId);
    },
    async sources() {
      return (await getViewer()).sourceProjectIds ?? [];
    },
    getViewer,
    async setGuardianConsent(minorGuestId, consent) {
      const base = `/api/public-apps/${encodeURIComponent(opts.appId)}/guardian/consents`;
      await call<unknown>({
        method: "POST",
        path: consent ? base : `${base}/${encodeURIComponent(minorGuestId)}/revoke`,
        body: consent ? { minor_guest_id: minorGuestId } : undefined,
      });
    },
  };
}
