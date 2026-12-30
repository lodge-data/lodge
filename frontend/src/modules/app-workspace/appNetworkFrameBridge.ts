import {
  parseEmbeddedNetworkState,
  type EmbeddedNetworkPaneState,
} from "./appEmbeddedNetworkState";
import {
  parsePanePicture,
  type AppNetworkPanePicture,
} from "./appNetworkPanePicture";
import { apiFetchStream, getApiEnvironmentContext } from "@/api/client";
import { UUID_PATTERN } from "./appRuntimeContext";
import type { AppThemeSnapshot } from "./appTheme";
import type {
  AppNetworkFrameRequest,
  AppNetworkFrameResponse,
  SerializedRequestInit,
} from "./appNetworkEmbedProtocol";
import { defineSourceText } from "@/lib/i18n";
import { previewSourceProjects } from "./appPreviewSources";
import {
  READ_REQUEST_HEADER,
  projectPathSegment,
} from "@/api/environmentContext";

const MAX_NETWORK_RESPONSE_BYTES = 128 * 1024 * 1024;
const MAX_NETWORK_REQUEST_BYTES = 64 * 1024 * 1024;
const ALLOWED_PATHS = [
  "/network/",
  "/realtime/",
  "/ontology/",
  "/publications/",
  "/citations/",
  "/assets/",
  "/tables/",
  "/operations/",
  "/approval-runs/",
  "/admin/entity-types",
] as const;

function matchesPathPrefix(path: string, prefix: string): boolean {
  const base = prefix.endsWith("/") ? prefix.slice(0, -1) : prefix;
  return (
    path === base || path.startsWith(`${base}/`) || path.startsWith(`${base}?`)
  );
}

/** The allowlisted path the frame asked for and the project ids it names
 *  there: each `project_id` query value and the path's project segment (the
 *  one the branch decision reads). */
function scopedPath(
  path: string,
  projectId: string,
): { path: string; named: string[] } {
  if (
    !path.startsWith("/") ||
    path.startsWith("//") ||
    path.includes("\\") ||
    /%2f|%5c/i.test(path)
  ) {
    throw new Error(
      defineSourceText(
        "The embedded network requested an unsupported API path.",
      ),
    );
  }
  const url = new URL(path, "https://lodge.invalid");
  const normalized = `${url.pathname}${url.search}`;
  const allowed =
    normalized === "/auth/me" ||
    normalized === "/i18n/locales" ||
    normalized === `/projects/${encodeURIComponent(projectId)}/files/upload` ||
    ALLOWED_PATHS.some((prefix) => matchesPathPrefix(normalized, prefix));
  if (!allowed) {
    throw new Error(
      defineSourceText(
        "The embedded network requested an unsupported API path.",
      ),
    );
  }
  const fromPath = projectPathSegment(url.pathname);
  return {
    path: normalized,
    named: [
      ...url.searchParams.getAll("project_id"),
      ...(fromPath === undefined ? [] : [fromPath]),
    ],
  };
}

/** The `project_id` values a JSON or form body names, after its size checks. */
function bodyProjects(init: SerializedRequestInit): string[] {
  const named: string[] = [];
  const body = init.body;
  if (typeof body === "string") {
    if (new TextEncoder().encode(body).byteLength > MAX_NETWORK_REQUEST_BYTES) {
      throw new Error(
        defineSourceText(
          "The embedded network request exceeds the 64 MB limit.",
        ),
      );
    }
    const contentType = new Headers(init.headers).get("content-type") ?? "";
    if (contentType.includes("application/json")) {
      let parsed: unknown;
      try {
        parsed = JSON.parse(body);
      } catch (error) {
        if (error instanceof SyntaxError) return named;
        throw error;
      }
      collectJsonProjects(parsed, named);
    }
    return named;
  }
  if (
    body instanceof ArrayBuffer &&
    body.byteLength > MAX_NETWORK_REQUEST_BYTES
  ) {
    throw new Error(
      defineSourceText("The embedded network request exceeds the 64 MB limit."),
    );
  }
  if (body instanceof Blob && body.size > MAX_NETWORK_REQUEST_BYTES) {
    throw new Error(
      defineSourceText("The embedded network request exceeds the 64 MB limit."),
    );
  }
  if (body && "formData" in body) {
    let bytes = 0;
    for (const [name, value] of body.formData) {
      bytes +=
        typeof value === "string"
          ? new TextEncoder().encode(value).byteLength
          : value.size;
      if (name === "project_id") named.push(String(value));
    }
    if (bytes > MAX_NETWORK_REQUEST_BYTES) {
      throw new Error(
        defineSourceText(
          "The embedded network request exceeds the 64 MB limit.",
        ),
      );
    }
  }
  return named;
}

function collectJsonProjects(value: unknown, named: string[]): void {
  const pending: unknown[] = [value];
  let visited = 0;
  while (pending.length) {
    const current = pending.pop();
    visited += 1;
    if (visited > 10_000) {
      throw new Error(
        defineSourceText("The embedded network request body is too complex."),
      );
    }
    if (!current || typeof current !== "object") continue;
    if (Array.isArray(current)) {
      pending.push(...current);
      continue;
    }
    for (const [key, child] of Object.entries(current)) {
      if (key === "project_id") named.push(String(child));
      pending.push(child);
    }
  }
}

/**
 * Refuses a frame request that names a project other than the workspace's,
 * unless it is a GET of a source project the app reads in this preview
 * (`previewSourceProjects`). A source is read only, and the frame's other
 * methods cannot be told apart from writes, so they stay on the workspace.
 * The URL must name one project, so the branch decision
 * (`apiEnvironmentHeaders`) reads the same project the request does.
 */
async function assertFrameProjects(
  projectId: string,
  workspaceId: string | undefined,
  method: string,
  inPath: readonly string[],
  inBody: readonly string[],
): Promise<void> {
  const own = projectId.toLowerCase();
  const foreignBody = inBody.filter((id) => id.toLowerCase() !== own);
  const foreignPath = inPath.filter((id) => id.toLowerCase() !== own);
  if (foreignBody.length === 0 && foreignPath.length === 0) return;
  if (new Set(inPath.map((id) => id.toLowerCase())).size > 1) {
    throw new Error(
      defineSourceText(
        "The embedded network requested an unsupported API path.",
      ),
    );
  }
  const sources = await previewSourceProjects(workspaceId);
  const isSource = (id: string) => sources.includes(id.toLowerCase());
  if (!foreignPath.every(isSource)) {
    throw new Error(
      defineSourceText(
        "The embedded network requested an unsupported API path.",
      ),
    );
  }
  if (!foreignBody.every(isSource)) {
    throw new Error(
      defineSourceText("The embedded network request crossed project scope."),
    );
  }
  if (method !== "GET") {
    throw new Error(
      defineSourceText(
        "The embedded network reads a source project with GET requests only.",
      ),
    );
  }
}

export function requestBody(
  body: SerializedRequestInit["body"],
): BodyInit | null {
  if (!body || typeof body === "string" || body instanceof Blob) return body;
  if (body instanceof ArrayBuffer) return body;
  const formData = new FormData();
  for (const [name, value] of body.formData) formData.append(name, value);
  return formData;
}

/**
 * How a frame's request reaches the API. The workspace host sends it as the
 * signed-in operator, scoped to the project (``workspaceFrameFetch``); a
 * published app's host sends it to the publication's public reads.
 */
export type AppNetworkFrameFetch = (
  path: string,
  init: SerializedRequestInit,
  signal: AbortSignal,
) => Promise<Response>;

/** The signed-in workspace's frame fetch: allowlisted paths in ``projectId``,
 *  or GET reads of a source project the app reads (``workspaceId``'s). */
export function workspaceFrameFetch(
  projectId: string,
  workspaceId?: string,
): AppNetworkFrameFetch {
  return async (rawPath, init, signal) => {
    const { path, named } = scopedPath(rawPath, projectId);
    const environment = getApiEnvironmentContext();
    if (environment && environment.projectId !== projectId) {
      throw new Error(
        defineSourceText("The embedded network project context is stale."),
      );
    }
    await assertFrameProjects(
      projectId,
      workspaceId,
      (init.method ?? "GET").toUpperCase(),
      named,
      bodyProjects(init),
    );
    const headers = new Headers(init.headers);
    // Only the host declares a read; a source GET reads its Main because its
    // URL addresses the source (`apiEnvironmentHeaders`).
    headers.delete(READ_REQUEST_HEADER);
    headers.set("X-Lodge-Project-Id", projectId);
    return apiFetchStream(path, {
      method: init.method,
      headers,
      body: requestBody(init.body),
      signal,
    });
  };
}

async function proxyFetch(
  request: Extract<AppNetworkFrameRequest, { type: "fetch" }>,
  frameFetch: AppNetworkFrameFetch,
  signal: AbortSignal,
  emit: (message: AppNetworkFrameResponse, transfer?: Transferable[]) => void,
): Promise<void> {
  const response = await frameFetch(request.path, request.init, signal);
  if (response.headers.get("content-type")?.includes("text/event-stream")) {
    emit({
      type: "fetch-stream-start",
      requestId: request.requestId,
      status: response.status,
      statusText: response.statusText,
      headers: [...response.headers.entries()],
    });
    const reader = response.body?.getReader();
    if (!reader) {
      emit({
        type: "fetch-stream-chunk",
        requestId: request.requestId,
        done: true,
      });
      return;
    }
    while (true) {
      const chunk = await reader.read();
      if (chunk.done) {
        emit({
          type: "fetch-stream-chunk",
          requestId: request.requestId,
          done: true,
        });
        return;
      }
      const body = chunk.value.buffer.slice(
        chunk.value.byteOffset,
        chunk.value.byteOffset + chunk.value.byteLength,
      ) as ArrayBuffer;
      emit(
        {
          type: "fetch-stream-chunk",
          requestId: request.requestId,
          body,
          done: false,
        },
        [body],
      );
    }
  }
  const declaredSize = Number(response.headers.get("content-length"));
  if (
    Number.isFinite(declaredSize) &&
    declaredSize > MAX_NETWORK_RESPONSE_BYTES
  ) {
    throw new Error(
      defineSourceText(
        "The embedded network response exceeds the 128 MB limit.",
      ),
    );
  }
  const body = await response.arrayBuffer();
  if (body.byteLength > MAX_NETWORK_RESPONSE_BYTES) {
    throw new Error(
      defineSourceText(
        "The embedded network response exceeds the 128 MB limit.",
      ),
    );
  }
  emit(
    {
      type: "fetch-result",
      requestId: request.requestId,
      status: response.status,
      statusText: response.statusText,
      headers: [...response.headers.entries()],
      body,
    },
    [body],
  );
}

export interface AppNetworkFrameConnection {
  command: (command: Record<string, unknown>) => Promise<unknown>;
  picture: () => Promise<AppNetworkPanePicture>;
  configure: (initialData: Record<string, unknown>) => void;
  theme: (theme: AppThemeSnapshot) => void;
  dispose: () => void;
}

/** Length caps on the card-link event fields: an action is an author-chosen
 *  route name and an entity id is a UUID; anything longer is a malformed or
 *  hostile frame message and is dropped. */
const MAX_CARD_LINK_FIELD_LENGTH = 256;

/** An entity id off a frame message: only a UUID reaches a URL or an app. */
const isEntityId = (value: unknown): value is string =>
  typeof value === "string" && UUID_PATTERN.test(value);

export function attachAppNetworkFrameBridge(
  port: MessagePort,
  frameFetch: AppNetworkFrameFetch,
  handlers?: {
    onCardLink?: (action: string, entityId: string) => void;
    onOpenEntity?: (entityId: string) => void;
    onPaneState?: (state: EmbeddedNetworkPaneState) => void;
  },
): AppNetworkFrameConnection {
  let closed = false;
  let nextRequestId = 1;
  const fetches = new Map<number, AbortController>();
  const pending = new Map<
    number,
    { resolve: (value: unknown) => void; reject: (error: Error) => void }
  >();

  port.onmessage = (
    event: MessageEvent<AppNetworkFrameRequest | AppNetworkFrameResponse>,
  ) => {
    const message = event.data;
    if (message.type === "fetch") {
      const controller = new AbortController();
      fetches.set(message.requestId, controller);
      void proxyFetch(
        message,
        frameFetch,
        controller.signal,
        (result, transfer) => {
          if (!closed) port.postMessage(result, transfer ?? []);
        },
      )
        .catch((error) => {
          if (!closed && !controller.signal.aborted) {
            port.postMessage({
              type: "request-result",
              requestId: message.requestId,
              error: error instanceof Error ? error.message : String(error),
            } satisfies AppNetworkFrameResponse);
          }
        })
        .finally(() => fetches.delete(message.requestId));
      return;
    }
    if (message.type === "cancel-fetch") {
      fetches.get(message.requestId)?.abort();
      return;
    }
    if (message.type === "card-link") {
      if (
        typeof message.action === "string" &&
        message.action.length > 0 &&
        message.action.length <= MAX_CARD_LINK_FIELD_LENGTH &&
        isEntityId(message.entityId)
      ) {
        handlers?.onCardLink?.(message.action, message.entityId);
      }
      return;
    }
    if (message.type === "open-entity") {
      if (isEntityId(message.entityId))
        handlers?.onOpenEntity?.(message.entityId);
      return;
    }
    if (message.type === "pane-state") {
      // Re-derived rather than trusted: the frame runs the operator's own
      // pane, but this crosses a message boundary, and the shape an app
      // receives is the one this host defines.
      const state = parseEmbeddedNetworkState(message.state);
      if (state) handlers?.onPaneState?.(state);
      return;
    }
    if (message.type !== "request-result") return;
    const waiter = pending.get(message.requestId);
    if (!waiter) return;
    pending.delete(message.requestId);
    if (message.error) waiter.reject(new Error(message.error));
    else waiter.resolve(message.result);
  };
  port.start();
  const post = (message: AppNetworkFrameRequest) => {
    if (!closed) port.postMessage(message);
  };

  const ask = (question: (requestId: number) => AppNetworkFrameRequest) =>
    new Promise<unknown>((resolve, reject) => {
      if (closed) {
        reject(
          new Error(defineSourceText("Embedded network frame is closed.")),
        );
        return;
      }
      const requestId = nextRequestId++;
      const timeout = globalThis.setTimeout(() => {
        pending.delete(requestId);
        reject(
          new Error(defineSourceText("Embedded network command timed out.")),
        );
      }, 30_000);
      pending.set(requestId, {
        resolve: (value) => {
          globalThis.clearTimeout(timeout);
          resolve(value);
        },
        reject: (error) => {
          globalThis.clearTimeout(timeout);
          reject(error);
        },
      });
      post(question(requestId));
    });

  return {
    command: (command) =>
      ask((requestId) => ({ type: "command", requestId, command })),
    picture: async () =>
      parsePanePicture(await ask((requestId) => ({ type: "picture", requestId }))),
    configure: (initialData) => post({ type: "configure", initialData }),
    theme: (theme) => post({ type: "theme", theme }),
    dispose: () => {
      closed = true;
      for (const controller of fetches.values()) controller.abort();
      for (const waiter of pending.values()) {
        waiter.reject(
          new Error(defineSourceText("Embedded network frame closed.")),
        );
      }
      fetches.clear();
      pending.clear();
      port.close();
    },
  };
}
