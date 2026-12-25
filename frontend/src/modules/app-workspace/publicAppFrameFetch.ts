import { BASE_URL } from "@/api/client";
import { publicAppBasemapResponse } from "./publicAppBasemapResponse";
import { requestBody, type AppNetworkFrameFetch } from "./appNetworkFrameBridge";
import type { PublicAppTransport } from "./publicAppBridge";
import { namedSourceProject } from "./publicAppSourceProject";
import { abortableWait } from "@/lib/abortableWait";

/** Requests an embedded pane's frame may have in flight at once. A map asks for
 *  dozens of tiles together; the publication admits a bounded number per
 *  visitor, so the burst is queued here rather than refused there. */
const FRAME_CONCURRENCY = 8;
/** Times a refused frame request (429, 503) is retried after its Retry-After. */
const FRAME_RETRIES = 2;
const MAX_RETRY_AFTER_SECONDS = 10;
/** Unauthenticated platform reads a frame makes, served from the API as they are. */
const FRAME_PASSTHROUGH = new Set(["/i18n/locales"]);

function frameLimiter(capacity: number) {
  let active = 0;
  const waiting: { interactive: boolean; resume: () => void }[] = [];
  return async <T>(task: () => Promise<T>, interactive = false): Promise<T> => {
    if (active >= capacity) {
      await new Promise<void>((resume) => {
        const next = { interactive, resume };
        const firstBackground = waiting.findIndex((entry) => !entry.interactive);
        if (interactive && firstBackground >= 0) waiting.splice(firstBackground, 0, next);
        else waiting.push(next);
      });
    } else active += 1;
    try {
      return await task();
    } finally {
      const next = waiting.shift();
      if (next) next.resume();
      else active -= 1;
    }
  };
}

function retryDelaySeconds(response: Response): number | null {
  if (response.status !== 429 && response.status !== 503) return null;
  const raw = response.headers.get("retry-after");
  if (raw === null || !raw.trim()) return null;
  const seconds = Number(raw);
  return Number.isFinite(seconds) && seconds >= 0
    ? Math.min(seconds, MAX_RETRY_AFTER_SECONDS)
    : null;
}

/**
 * How an embedded pane uses the publication's read and operation routes.
 *
 * The pane asks for the signed-in paths it asks for in the workspace; each is
 * mapped onto the publication's public route (the project dropped from path
 * and query, since the server pins the publication's, unless it names a source
 * project, which is forwarded for the server to check) and sent with the
 * user's read credential. Operations use the host's separate Lodge credential
 * once, preserving their method and body. A path no public route serves fails at once with a message
 * the pane shows, never a request left waiting.
 */
export function publicFrameFetch(
  transport: PublicAppTransport,
  fetchImpl: typeof fetch = (input, init) => fetch(input, init),
): AppNetworkFrameFetch {
  const limit = frameLimiter(FRAME_CONCURRENCY);
  return async (rawPath, init, signal) => {
    signal.throwIfAborted();
    if (!rawPath.startsWith("/") || rawPath.startsWith("//") || rawPath.includes("\\")) {
      throw new Error("The embedded network requested an unsupported API path.");
    }
    const url = new URL(rawPath, "https://lodge.invalid");
    const method = (init.method || "GET").toUpperCase();
    if (method === "GET" && FRAME_PASSTHROUGH.has(url.pathname)) {
      return fetchImpl(`${BASE_URL}${url.pathname}`, { credentials: "omit", signal });
    }
    const operationPath = transport.operationRoutes.resolve(method, url.pathname);
    const publicPath = operationPath ?? transport.routes.resolve(method, url.pathname);
    if (publicPath === null) {
      throw new Error(
        `This map feature is not available in a public app: ${method} ${url.pathname}`,
      );
    }
    // A source project the pane names travels as `project_id`, as the app's own
    // reads do; the server answers 404 for one the app does not read. The
    // placeholder id and no id mean the publication's own project.
    const source =
      operationPath === null
        ? namedSourceProject(transport.routes, method, url.pathname, {
            project_id: url.searchParams.get("project_id"),
          })
        : null;
    url.searchParams.delete("project_id");
    if (source !== null) url.searchParams.set("project_id", source);
    const query = url.searchParams.toString();
    const headers = new Headers(init.headers);
    headers.delete("authorization");
    for (const name of ["x-lodge-project-id", "x-lodge-branch-id", "x-tenant-id"]) {
      headers.delete(name);
    }
    const request: RequestInit = {
      method,
      headers,
      body: requestBody(init.body),
      signal,
    };
    const target = query ? `${publicPath}?${query}` : publicPath;
    if (operationPath !== null) {
      return limit(() => {
        signal.throwIfAborted();
        return transport.sendOperation(target, request, { method, path: url.pathname });
      }, true);
    }
    const interactive = /^\/network\/(entity\/|search(?:$|\/))/.test(url.pathname);
    for (let attempt = 0; ; attempt += 1) {
      signal.throwIfAborted();
      const response = await limit(() => {
        signal.throwIfAborted();
        return transport.send(target, request);
      }, interactive);
      const delay = retryDelaySeconds(response);
      if (delay === null || attempt >= FRAME_RETRIES) {
        return publicAppBasemapResponse(response, url.pathname, transport.publicationPrefix);
      }
      // A throttled tile must not hold a connection slot while it waits.
      await abortableWait(delay * 1000, signal);
    }
  };
}
