import {
  PIPELINE_ENDPOINTS,
  pipelineRoutePattern,
} from "../../../../sdks/typescript/src/pipelines";
import { apiFetch, apiFetchArrayBuffer } from "@/api/client";
import { CURRENT_PROJECT } from "../../../../sdks/typescript/src/ontology";
import { UUID_PATTERN } from "./appRuntimeContext";
import { requestProject } from "./appPreviewSources";
import {
  FILE_UPLOAD_ENDPOINTS,
  fileUploadRoutePattern,
} from "../../../../sdks/typescript/src/file_uploads";

// The host allowlists every shared-SDK route and substitutes the workspace's
// project (or a source project it reads, see appPreviewSources) for `current`.

type JsonObject = Record<string, unknown>;

export {
  AppApiFailureError,
  AppApiRequestError,
  apiRequestRpcError,
  isTransientApiFailure,
  repeatDropped,
} from "./appApiErrors";
import { AppApiRequestError, appApiFailure } from "./appApiErrors";
import { isRawJsonApiRequest, queryParams } from "./appApiRequestShape";
export { isRawJsonApiRequest, queryParams } from "./appApiRequestShape";

/** JSON that stays encoded until it reaches the preview frame. */
export class AppApiJsonBuffer {
  readonly buffer: ArrayBuffer;

  constructor(buffer: ArrayBuffer) {
    this.buffer = buffer;
  }
}
export const UUID = UUID_PATTERN.source.slice(1, -1);
export const PROPERTY = "[^/]{1,200}";
/** Asset kinds are a path segment, so they may not introduce one. */
const KIND = "[a-z][a-z0-9_-]{0,63}";

type AllowedMethod = "GET" | "POST" | "PATCH" | "DELETE";

/**
 * Review decisions made from app code. The host names the workspace on these
 * so the run's audit trail records which app the decision came from. For a
 * proposal that is attribution, not authorization: the header is set by this
 * host, which runs in the operator's own tab, and the server still decides as
 * the signed-in user with every capability, required-role, and subject check
 * it applies to the approvals queue. It also tells the server the request is
 * app code, which is refused an agent's output held for human review.
 */
const APP_DECISION_ROUTE = new RegExp(
  `^/ontology/operation-runs/${UUID}/(approve|cancel|request-revision)$`,
  "i",
);
/** Edits of a pending run's values before a decision, marked the same way:
 * editing an agent's held output is part of deciding it. */
const APP_REVIEW_EDIT_ROUTE = new RegExp(
  `^/ontology/operation-runs/${UUID}/(parameters|target-properties)$`,
  "i",
);
export const APP_WORKSPACE_HEADER = "X-Lodge-App-Workspace-Id";

// Batch POST reads are marked here so writes alone invalidate the read cache.
const ALLOWED_ROUTES: readonly {
  method: AllowedMethod;
  pattern: RegExp;
  readOnly?: boolean;
}[] = [
  ...Object.entries(FILE_UPLOAD_ENDPOINTS).flatMap(([name, route]) =>
    route.method === "PUT"
      ? []
      : [
          {
            method: route.method,
            pattern: fileUploadRoutePattern(
              name as keyof typeof FILE_UPLOAD_ENDPOINTS,
              CURRENT_PROJECT,
              UUID,
            ),
          },
        ],
  ),
  {
    method: "GET",
    pattern: new RegExp(`^/projects/${CURRENT_PROJECT}/ontology/effective$`),
  },
  { method: "GET", pattern: /^\/ontology\/entities\/page$/ },
  { method: "POST", pattern: /^\/ontology\/entities\/page$/, readOnly: true },
  { method: "POST", pattern: /^\/ontology\/entities\/batch$/, readOnly: true },
  { method: "POST", pattern: /^\/ontology\/dependencies$/, readOnly: true },
  {
    method: "POST",
    pattern: /^\/ontology\/identifiers\/resolve$/,
    readOnly: true,
  },
  {
    method: "POST",
    pattern: /^\/ontology\/entities\/relationships\/batch$/,
    readOnly: true,
  },
  {
    method: "POST",
    pattern: /^\/ontology\/relationships\/traverse$/,
    readOnly: true,
  },
  {
    method: "POST",
    pattern: /^\/ontology\/entities\/timeseries-snapshot\/batch$/,
    readOnly: true,
  },
  { method: "GET", pattern: /^\/ontology\/entities\/facets$/ },
  { method: "GET", pattern: /^\/ontology\/entities\/property-values$/ },
  { method: "GET", pattern: /^\/ontology\/relationships$/ },
  { method: "GET", pattern: /^\/ontology\/operational-runtime$/ },
  { method: "GET", pattern: new RegExp(`^/ontology/entities/${UUID}$`, "i") },
  {
    method: "GET",
    pattern: new RegExp(`^/ontology/entities/${UUID}/relationships$`, "i"),
  },
  {
    method: "GET",
    pattern: new RegExp(`^/ontology/entities/${UUID}/timeseries$`, "i"),
  },
  {
    method: "GET",
    pattern: new RegExp(
      `^/ontology/entities/${UUID}/timeseries/${PROPERTY}$`,
      "i",
    ),
  },
  {
    method: "GET",
    pattern: new RegExp(`^/ontology/entities/${UUID}/lifecycle$`, "i"),
  },
  {
    method: "GET",
    pattern: new RegExp(`^/ontology/entities/${UUID}/document-citations$`, "i"),
  },
  // Computed property values and whether each is stale (the SDK's
  // ontology-computed-values module). Published apps serve the same read.
  {
    method: "GET",
    pattern: new RegExp(`^/ontology/entities/${UUID}/computed-values$`, "i"),
  },
  { method: "GET", pattern: /^\/network\/search$/ },
  { method: "GET", pattern: /^\/network\/graph$/ },
  // Operations: reads, then the writes, including the review decisions
  // described at APP_DECISION_ROUTE.
  { method: "GET", pattern: /^\/ontology\/operation-types$/ },
  {
    method: "GET",
    pattern: new RegExp(`^/ontology/entities/${UUID}/operations$`, "i"),
  },
  { method: "GET", pattern: /^\/ontology\/operation-runs$/ },
  {
    method: "GET",
    pattern: new RegExp(`^/ontology/operation-runs/${UUID}/events$`, "i"),
  },
  { method: "POST", pattern: /^\/ontology\/operation-runs$/ },
  // Creating an object, with any files uploaded for it as its evidence.
  { method: "POST", pattern: /^\/ontology\/entities$/ },
  // A property value backed by a verified document quote. The server checks
  // the quote and the caller's access to the document before writing.
  {
    method: "POST",
    pattern: new RegExp(
      `^/ontology/entities/${UUID}/properties/${PROPERTY}/document-evidence$`,
      "i",
    ),
  },
  { method: "POST", pattern: APP_DECISION_ROUTE },
  {
    method: "POST",
    pattern: new RegExp(`^/ontology/operation-runs/${UUID}/execute$`, "i"),
  },
  {
    method: "PATCH",
    pattern: new RegExp(`^/ontology/operation-runs/${UUID}/parameters$`, "i"),
  },
  {
    method: "PATCH",
    pattern: new RegExp(
      `^/ontology/operation-runs/${UUID}/target-properties$`,
      "i",
    ),
  },
  ...Object.entries(PIPELINE_ENDPOINTS).map(([name, route]) => ({
    method: route.method,
    pattern: pipelineRoutePattern(
      name as keyof typeof PIPELINE_ENDPOINTS,
      CURRENT_PROJECT,
      UUID,
    ),
  })),
  {
    method: "POST",
    pattern: new RegExp(
      `^/projects/${CURRENT_PROJECT}/files/${UUID}/promote$`,
      "i",
    ),
  },
  // Assets.
  {
    method: "GET",
    pattern: new RegExp(`^/assets/${KIND}/${UUID}/lineage$`, "i"),
  },
  {
    method: "GET",
    pattern: new RegExp(`^/assets/${KIND}/${UUID}/citations$`, "i"),
  },
  {
    method: "GET",
    pattern: new RegExp(`^/assets/${KIND}/${UUID}/upstream-evidence$`, "i"),
  },
  { method: "GET", pattern: /^\/search\/assets$/ },
  // Document pages and quote checks. The host pins project_id in the query,
  // and the server refuses a document outside that project.
  {
    method: "GET",
    pattern: new RegExp(`^/documents/${UUID}/pages/[1-9][0-9]{0,6}$`, "i"),
  },
  {
    method: "POST",
    pattern: new RegExp(`^/documents/${UUID}/verify-quote$`, "i"),
    readOnly: true,
  },
  { method: "GET", pattern: new RegExp(`^/tables/${UUID}/preview$`, "i") },
  {
    method: "POST",
    pattern: new RegExp(`^/tables/${UUID}/live-source-row$`, "i"),
    readOnly: true,
  },
  // Videos, and playback URLs for one project audio or video file. Minting
  // mutates nothing; the server grants only a file the operator may read.
  {
    method: "GET",
    pattern: new RegExp(`^/projects/${CURRENT_PROJECT}/videos$`),
  },
  {
    method: "GET",
    pattern: new RegExp(`^/projects/${CURRENT_PROJECT}/videos/${UUID}$`, "i"),
  },
  {
    method: "POST",
    pattern: new RegExp(
      `^/projects/${CURRENT_PROJECT}/files/${UUID}/media-url$`,
      "i",
    ),
    readOnly: true,
  },
  // A video file's keyframe storyboard manifest; its sheets are bytes and
  // travel over the binary bridge.
  {
    method: "GET",
    pattern: new RegExp(
      `^/projects/${CURRENT_PROJECT}/files/${UUID}/storyboard$`,
      "i",
    ),
  },
  {
    method: "GET",
    pattern: new RegExp(`^/network/entity/${UUID}/timeseries-snapshot$`, "i"),
  },
  // Insights: one entity's brief, and the recorded scores that moved.
  {
    method: "GET",
    pattern: new RegExp(`^/network/entity/${UUID}/brief$`, "i"),
  },
  { method: "GET", pattern: /^\/network\/entity-scores$/ },
];

const MAX_BODY_BYTES = 128 * 1024;

export function invalid(message: string): never {
  throw new AppApiRequestError(message);
}

export function isAppApiRpcMethod(method: string): boolean {
  return method === "api";
}

/** Whether an allowed request mutates and must invalidate cached reads. */
export function isAppApiWriteRequest(rawArgs: unknown): boolean {
  if (!rawArgs || typeof rawArgs !== "object" || Array.isArray(rawArgs))
    return false;
  const request = rawArgs as JsonObject;
  const method = request.method ?? "GET";
  if (method === "GET") return false;
  const path = request.path;
  if (typeof path !== "string") return false;
  return ALLOWED_ROUTES.some(
    (route) =>
      route.readOnly !== true &&
      route.method === method &&
      route.pattern.test(path),
  );
}

function requestObject(value: unknown): JsonObject {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    invalid("api requests must be an object.");
  }
  const request = value as JsonObject;
  for (const key of Object.keys(request)) {
    if (
      ![
        "method",
        "path",
        "query",
        "body",
        "approval",
        "folderId",
        "idempotencyKey",
      ].includes(key)
    )
      invalid(`Unknown api option: ${key}`);
  }
  if (
    request.folderId !== undefined &&
    (typeof request.folderId !== "string" ||
      !UUID_PATTERN.test(request.folderId) ||
      request.method !== "POST" ||
      typeof request.path !== "string" ||
      !(
        fileUploadRoutePattern("finalize", CURRENT_PROJECT, UUID).test(
          request.path,
        ) ||
        new RegExp(
          `^/projects/${CURRENT_PROJECT}/files/${UUID}/promote$`,
          "i",
        ).test(request.path)
      ))
  )
    invalid("folderId is valid only on file finalization or promotion.");
  // Host-only hint, never forwarded: the app presents the approval for the
  // run this creation makes, so the host keeps its dialog closed.
  if (
    request.approval !== undefined &&
    (request.approval !== "app" ||
      request.method !== "POST" ||
      request.path !== "/ontology/operation-runs")
  ) {
    invalid('api approval must be "app" and only on operation run creation.');
  }
  // Forwarded as the Idempotency-Key header: a retried run creation returns
  // the original run instead of executing again.
  if (
    request.idempotencyKey !== undefined &&
    (typeof request.idempotencyKey !== "string" ||
      !/^[\x21-\x7e]{1,200}$/.test(request.idempotencyKey) ||
      request.method !== "POST" ||
      request.path !== "/ontology/operation-runs")
  ) {
    invalid(
      "api idempotencyKey must be 1-200 visible ASCII characters, and only on operation run creation.",
    );
  }
  return request;
}

/** Whether the host would forward this request, without raising. */
export function isAllowedAppApiRoute(method: string, path: string): boolean {
  return (
    path.length <= 600 &&
    !path.includes("?") &&
    !path.includes("#") &&
    ALLOWED_ROUTES.some(
      (route) => route.method === method && route.pattern.test(path),
    )
  );
}

function allowedPath(method: string, path: unknown): string {
  if (typeof path !== "string" || path.length > 600 || /[?#]/.test(path)) {
    invalid("api path is not valid.");
  }
  if (!isAllowedAppApiRoute(method, path)) {
    invalid(`api route is not available to apps: ${method} ${path}`);
  }
  return path;
}

export async function dispatchAppApiRpc(
  projectId: string,
  rawArgs: unknown,
  signal: AbortSignal,
  workspaceId?: string,
): Promise<unknown> {
  const request = requestObject(rawArgs);
  const method = (request.method ?? "GET") as AllowedMethod;
  if (!["GET", "POST", "PATCH", "DELETE"].includes(method))
    invalid("api method must be GET, POST, PATCH, or DELETE.");
  const target = await requestProject(projectId, workspaceId, request, (to) =>
    isAppApiWriteRequest({ ...request, method, path: to }),
  );
  const { read } = target;
  const path = allowedPath(method, target.path).replace(
    `/projects/${CURRENT_PROJECT}/`,
    `/projects/${encodeURIComponent(target.project)}/`,
  );
  const url = `${path}?${queryParams(target.project, request.query)}`;
  if (method === "GET") {
    if (request.body !== undefined)
      invalid("api GET requests cannot carry a body.");
    if (isRawJsonApiRequest("api", request)) {
      return new AppApiJsonBuffer(
        await apiFetchArrayBuffer(url, { ...read, signal }),
      );
    }
    return apiFetch<unknown>(url, { ...read, signal });
  }
  const bodyValue = request.body ?? {};

  // These operation fields are server-owned.
  if (method === "POST" && path === "/ontology/operation-runs") {
    if (!bodyValue || typeof bodyValue !== "object" || Array.isArray(bodyValue))
      invalid("api body must be an object.");
    for (const field of ["proposed_by_kind", "source_refs"]) {
      if (field in (bodyValue as JsonObject))
        invalid(`api body may not set ${field}.`);
    }
  }

  // The body names the project here, so the host pins it like the query.
  if (method === "POST" && path === "/ontology/entities") {
    if (!bodyValue || typeof bodyValue !== "object" || Array.isArray(bodyValue))
      invalid("api body must be an object.");
    (bodyValue as JsonObject).project_id = projectId;
  }

  const body = JSON.stringify(bodyValue);
  if (new TextEncoder().encode(body).byteLength > MAX_BODY_BYTES)
    invalid("api body is too large.");
  if (!isAppApiWriteRequest(request)) {
    if (isRawJsonApiRequest("api", request)) {
      return new AppApiJsonBuffer(
        await apiFetchArrayBuffer(url, {
          method,
          headers: { "Content-Type": "application/json", ...read.headers },
          body,
          signal,
        }),
      );
    }
    return apiFetch<unknown>(url, { ...read, method, body, signal });
  }
  const headers: Record<string, string> =
    workspaceId &&
    UUID_PATTERN.test(workspaceId) &&
    (APP_DECISION_ROUTE.test(path) || APP_REVIEW_EDIT_ROUTE.test(path))
      ? { [APP_WORKSPACE_HEADER]: workspaceId }
      : {};
  if (typeof request.folderId === "string")
    headers["X-Lodge-Library-Folder"] = request.folderId;
  if (typeof request.idempotencyKey === "string")
    headers["Idempotency-Key"] = request.idempotencyKey;
  try {
    return await apiFetch<unknown>(url, {
      method,
      body,
      signal,
      ...(Object.keys(headers).length > 0 ? { headers } : {}),
    });
  } catch (error) {
    throw appApiFailure(error);
  }
}
