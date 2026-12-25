import { apiContextScope, invalidateApiContext } from "./readScope";
import { VIEW_AS_HEADER, getViewAs, runsAsViewed, viewedSessionKey } from "./viewAs";

export const BASE_URL = import.meta.env.VITE_API_URL ?? "/api";

export interface ApiEnvironmentContext {
  projectId: string;
  environmentId: string | null;
  tenantId?: string | null;
}

let context: ApiEnvironmentContext | null = null;

export function setApiEnvironmentContext(
  next: ApiEnvironmentContext | null,
): void {
  if (
    context?.projectId !== next?.projectId ||
    context?.environmentId !== next?.environmentId ||
    context?.tenantId !== next?.tenantId
  ) {
    invalidateApiContext();
  }
  context = next;
}

export function getApiEnvironmentContext(): ApiEnvironmentContext | null {
  return context;
}

const UUID_PATTERN =
  /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const READ_METHODS = new Set(["GET", "HEAD"]);

/** A request header, never sent, that declares a POST that only reads (a page
 * query or a batch read). Such a request addresses a project like a GET does. */
export const READ_REQUEST_HEADER = "X-Lodge-Read-Request";

// Unanchored, so a prefix (`/realtime/projects/{id}`) or an empty segment
// (`/network//projects/{id}`) cannot hide the project.
const PATH_PROJECT = /\/projects\/([^/?#]+)/;
const BASEMAP_PROJECT = /^\/network\/basemap\/([^/?#]+)/;

/** The project segment of a path as written: the one after the first
 * ``/projects/``, else a basemap path's ``/network/basemap/{id}``. */
export function projectPathSegment(path: string): string | undefined {
  return PATH_PROJECT.exec(path)?.[1] ?? BASEMAP_PROJECT.exec(path)?.[1];
}

/** The project a request addresses, read the way the API reads it: the path's
 * project segment, else a ``project_id`` query parameter. */
function addressedProjectId(path: string): string | null {
  const [pathname, query = ""] = path.split("?", 2);
  const segment = projectPathSegment(pathname);
  if (segment && UUID_PATTERN.test(segment)) return segment.toLowerCase();
  const param = new URLSearchParams(query).get("project_id");
  return param && UUID_PATTERN.test(param) ? param.toLowerCase() : null;
}

/** A branch belongs to one project. A read (GET, HEAD, or a POST declared with
 * ``READ_REQUEST_HEADER``) that addresses another project reads that project's
 * Main, so it goes without the branch header. A write keeps the header, so the
 * server refuses it rather than writing another project's Main from a branch. */
function branchAppliesTo(
  projectId: string,
  path: string | undefined,
  method: string | undefined,
  declaredRead: boolean,
): boolean {
  if (path === undefined) return true;
  if (!declaredRead && !READ_METHODS.has((method ?? "GET").toUpperCase())) return true;
  const addressed = addressedProjectId(path);
  return addressed === null || addressed === projectId.toLowerCase();
}

/** Headers every API request carries. ``path`` (relative to the API base),
 * when given, decides whether a view-as session applies to the request and,
 * with ``method``, whether the selected branch applies to the project it
 * addresses. */
export function apiEnvironmentHeaders(
  initial?: HeadersInit,
  path?: string,
  method?: string,
): Headers {
  const headers = new Headers(initial);
  const declaredRead = headers.has(READ_REQUEST_HEADER);
  headers.delete(READ_REQUEST_HEADER);
  if (context) {
    headers.set("X-Lodge-Project-Id", context.projectId);
    if (context.environmentId &&
      branchAppliesTo(context.projectId, path, method, declaredRead))
      headers.set("X-Lodge-Branch-Id", context.environmentId);
    if (context.tenantId && !headers.has("X-Tenant-Id"))
      headers.set("X-Tenant-Id", context.tenantId);
  }
  const viewAs = getViewAs();
  if (viewAs && (path === undefined || runsAsViewed(path)))
    headers.set(VIEW_AS_HEADER, viewAs.token);
  return headers;
}

/** The identity a GET is read under, including the authenticated context. */
export function readIdentityKey(path: string, init: RequestInit = {}): string {
  const headers = apiEnvironmentHeaders(init.headers, path, init.method);
  const tenant = headers.get("X-Tenant-Id") ?? "";
  const branch = headers.get("X-Lodge-Branch-Id") ?? "live";
  return `${apiContextScope()}:${branch}:${tenant}:${viewedSessionKey(path)}:${BASE_URL}${path}`;
}
