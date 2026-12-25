import {
  ApiRequestError,
  apiFetch,
  apiFetchArrayBuffer,
  apiFetchCachedArrayBufferResult,
} from "@/api/client";
import { CURRENT_PROJECT } from "../../../../sdks/typescript/src/ontology";
import { fileUploadRoutePattern } from "../../../../sdks/typescript/src/file_uploads";
import {
  APP_WORKSPACE_HEADER,
  UUID,
  invalid,
  queryParams,
} from "./appApiProxyBridge";
import { requestProject } from "./appPreviewSources";

// Bytes across the host bridge: stored content read back, and files an app
// uploads into its own project. Both are route-checked here, and the host
// substitutes the workspace's project for the \`current\` sentinel.

type JsonObject = Record<string, unknown>;

/** Routes whose response is bytes rather than JSON. */
const ALLOWED_BINARY_ROUTES: readonly RegExp[] = [
  new RegExp(`^/assets/entity/${UUID}/avatar$`, "i"),
  new RegExp(`^/projects/${CURRENT_PROJECT}/files/${UUID}/content$`, "i"),
  new RegExp(
    `^/projects/${CURRENT_PROJECT}/files/${UUID}/storyboard/[0-9]{1,5}$`,
    "i",
  ),
  /^\/network\/graph\/binary$/,
];

/** The only response headers shared modules may observe. */
const EXPOSED_BINARY_HEADERS = [
  "content-type",
  "etag",
  "x-lodge-network-graph-projection-status",
  "x-lodge-network-graph-current-signature",
] as const;

/** The all-null header record every non-graph binary response carries. */
const EMPTY_EXPOSED_HEADERS: Readonly<Record<string, string | null>> =
  Object.freeze(
    Object.fromEntries(EXPOSED_BINARY_HEADERS.map((name) => [name, null])),
  );

/** Statuses the SDK treats as answers rather than failures. */
const BINARY_CONTROL_STATUSES = new Set([202, 304, 404]);

/** Whether the host would serve this binary path, without raising. */
export function isAllowedAppBinaryPath(path: string): boolean {
  return (
    path.length <= 600 &&
    !path.includes("?") &&
    !path.includes("#") &&
    ALLOWED_BINARY_ROUTES.some((pattern) => pattern.test(path))
  );
}

function binaryPath(path: unknown): string {
  if (
    typeof path !== "string" ||
    path.length > 600 ||
    path.includes("?") ||
    path.includes("#")
  ) {
    invalid("apiBinary path is not valid.");
  }
  if (!ALLOWED_BINARY_ROUTES.some((pattern) => pattern.test(path)))
    invalid(`apiBinary route is not available to apps: ${path}`);
  return path;
}

function exposedHeaders(headers: Headers): Record<string, string | null> {
  const exposed: Record<string, string | null> = {};
  for (const name of EXPOSED_BINARY_HEADERS) {
    exposed[name] = headers.get(name);
  }
  return exposed;
}

export function isAppApiBinaryRpcMethod(method: string): boolean {
  return method === "apiBinary";
}

export async function dispatchAppApiBinaryRpc(
  projectId: string,
  rawArgs: unknown,
  signal: AbortSignal,
  workspaceId?: string,
): Promise<unknown> {
  if (!rawArgs || typeof rawArgs !== "object" || Array.isArray(rawArgs))
    invalid("apiBinary requests must be an object.");
  const request = rawArgs as JsonObject;
  for (const key of Object.keys(request)) {
    if (!["path", "query"].includes(key))
      invalid(`Unknown apiBinary option: ${key}`);
  }
  const target = await requestProject(projectId, workspaceId, request, () => false);
  const init = { ...target.read, signal };
  const path = binaryPath(target.path).replace(
    `/projects/${CURRENT_PROJECT}/`,
    `/projects/${encodeURIComponent(target.project)}/`,
  );
  const url = `${path}?${queryParams(target.project, request.query)}`;

  // The graph route preserves cache state and its ordinary 202 response.
  if (path === "/network/graph/binary") {
    const result = await apiFetchCachedArrayBufferResult(url, init);
    return {
      status: result.status,
      buffer: result.buffer,
      contentType: result.headers.get("content-type") ?? "",
      headers: exposedHeaders(result.headers),
    };
  }
  try {
    const buffer = await apiFetchArrayBuffer(url, init);
    return {
      status: 200,
      buffer,
      contentType: "",
      headers: EMPTY_EXPOSED_HEADERS,
    };
  } catch (error) {
    if (
      error instanceof ApiRequestError &&
      BINARY_CONTROL_STATUSES.has(error.status)
    ) {
      return {
        status: error.status,
        buffer: new ArrayBuffer(0),
        contentType: "",
        headers: EMPTY_EXPOSED_HEADERS,
      };
    }
    throw error;
  }
}

/** An app may upload into its own project's files... */
const UPLOAD_PATH = `/projects/${CURRENT_PROJECT}/files/upload`;
/** ...or ingest a document into it. The project travels as a form field,
 *  which the host sets itself: an app never names the project. */
const DOCUMENT_UPLOAD_PATH = "/documents/upload";
const CHUNK_UPLOAD_PATH = fileUploadRoutePattern(
  "chunk",
  CURRENT_PROJECT,
  UUID,
);

export function isAppApiUploadRpcMethod(method: string): boolean {
  return method === "apiUpload";
}

/**
 * Store a file the app holds in the workspace's project, as a File asset or an
 * ingested document. The server checks size, emptiness and the caller's right
 * to write content.
 */
export async function dispatchAppApiUploadRpc(
  projectId: string,
  rawArgs: unknown,
  signal: AbortSignal,
  workspaceId?: string,
): Promise<unknown> {
  if (!rawArgs || typeof rawArgs !== "object" || Array.isArray(rawArgs))
    invalid("apiUpload requests must be an object.");
  const request = rawArgs as JsonObject;
  if (
    typeof request.path === "string" &&
    CHUNK_UPLOAD_PATH.test(request.path)
  ) {
    if (
      Object.keys(request).some(
        (key) => !["path", "file", "sha256"].includes(key),
      )
    )
      invalid("Unknown upload chunk option.");
    if (
      !(request.file instanceof Blob) ||
      !request.file.size ||
      request.file.size > 8 * 1024 * 1024
    )
      invalid("Upload chunks must contain 1–8388608 bytes.");
    if (
      typeof request.sha256 !== "string" ||
      !/^[0-9a-f]{64}$/.test(request.sha256)
    )
      invalid("Upload chunks require a SHA-256 digest.");
    return apiFetch(
      request.path.replace(
        `/projects/${CURRENT_PROJECT}/`,
        `/projects/${encodeURIComponent(projectId)}/`,
      ),
      {
        method: "PUT",
        body: request.file,
        signal,
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Lodge-SHA256": request.sha256,
        },
      },
    );
  }
  for (const key of Object.keys(request)) {
    if (!["path", "file", "filename", "fields"].includes(key))
      invalid(`Unknown apiUpload option: ${key}`);
  }
  if (request.path !== UPLOAD_PATH && request.path !== DOCUMENT_UPLOAD_PATH)
    invalid(
      `apiUpload route is not available to apps: ${String(request.path)}`,
    );
  const fields = request.fields;
  if (fields !== undefined) {
    if (!fields || typeof fields !== "object" || Array.isArray(fields))
      invalid("apiUpload fields must be an object.");
    for (const key of Object.keys(fields as JsonObject)) {
      // project_id is accepted only to be replaced below.
      if (key !== "project_id" || request.path !== DOCUMENT_UPLOAD_PATH)
        invalid(`Unknown apiUpload field: ${key}`);
    }
  }
  if (!(request.file instanceof Blob)) invalid("apiUpload requires a file.");
  const filename = request.filename;
  if (
    typeof filename !== "string" ||
    !filename.trim() ||
    filename === "." ||
    filename === ".." ||
    /[\\/]/.test(filename)
  ) {
    invalid("apiUpload filename is not valid.");
  }
  const isDocument = request.path === DOCUMENT_UPLOAD_PATH;
  const body = new FormData();
  if (isDocument) body.append("project_id", projectId);
  body.append("file", request.file, filename);
  // Marking a document as app-originated makes the server process it on the
  // worker, so an app cannot hold request slots with inline ingestion.
  return apiFetch<unknown>(
    isDocument
      ? DOCUMENT_UPLOAD_PATH
      : `/projects/${encodeURIComponent(projectId)}/files/upload`,
    {
      method: "POST",
      body,
      signal,
      ...(isDocument
        ? { headers: { [APP_WORKSPACE_HEADER]: workspaceId || "app" } }
        : {}),
    },
  );
}
