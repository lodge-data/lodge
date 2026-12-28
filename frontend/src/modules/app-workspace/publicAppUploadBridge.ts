import { handleResponse } from "@/api/response";
import { CURRENT_PROJECT } from "../../../../sdks/typescript/src/ontology";
import { fileUploadRoutePattern } from "../../../../sdks/typescript/src/file_uploads";
import { UUID, invalid as refuse } from "./appApiProxyBridge";
import { appApiFailure } from "./appApiErrors";
import { UUID_PATTERN } from "./appRuntimeContext";
import type { PublicAppTransport } from "./publicAppBridge";

const UPLOAD_PATH = `/projects/${CURRENT_PROJECT}/files/upload`;
const CHUNK_UPLOAD_PATH = fileUploadRoutePattern(
  "chunk",
  CURRENT_PROJECT,
  UUID,
);
const FINALIZE_PATH = fileUploadRoutePattern(
  "finalize",
  CURRENT_PROJECT,
  UUID,
);
const PROMOTE_PATH = new RegExp(
  `^/projects/${CURRENT_PROJECT}/files/${UUID}/promote$`,
  "i",
);

export function isFolderDestinationRoute(method: string, path: string): boolean {
  return method === "POST" && (FINALIZE_PATH.test(path) || PROMOTE_PATH.test(path));
}

export function publicApiRequestObject(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) {
    refuse("api requests must be an object.");
  }
  const request = value as Record<string, unknown>;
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
    ) {
      refuse(`Unknown api option: ${key}`);
    }
  }
  if (
    request.folderId !== undefined &&
    (typeof request.folderId !== "string" ||
      !UUID_PATTERN.test(request.folderId) ||
      typeof request.method !== "string" ||
      typeof request.path !== "string" ||
      !isFolderDestinationRoute(request.method, request.path))
  ) {
    refuse("folderId is valid only on file finalization or promotion.");
  }
  if (
    request.approval !== undefined &&
    (request.approval !== "app" ||
      request.method !== "POST" ||
      request.path !== "/ontology/operation-runs")
  ) {
    refuse('api approval must be "app" and only on operation run creation.');
  }
  if (
    request.idempotencyKey !== undefined &&
    (typeof request.idempotencyKey !== "string" ||
      !/^[\x21-\x7e]{1,200}$/.test(request.idempotencyKey) ||
      request.method !== "POST" ||
      request.path !== "/ontology/operation-runs")
  ) {
    refuse(
      "api idempotencyKey must be 1-200 visible ASCII characters, and only on operation run creation.",
    );
  }
  return request;
}

/**
 * Forward authenticated file uploads (chunked parts and direct file uploads)
 * through a published app's Lodge operation credential.
 */
export async function dispatchPublicAppUpload(
  transport: PublicAppTransport,
  rawArgs: unknown,
  signal: AbortSignal,
): Promise<unknown> {
  if (!rawArgs || typeof rawArgs !== "object" || Array.isArray(rawArgs)) {
    refuse("apiUpload requests must be an object.");
  }
  const request = rawArgs as Record<string, unknown>;
  if (typeof request.path === "string" && CHUNK_UPLOAD_PATH.test(request.path)) {
    if (
      Object.keys(request).some(
        (key) => !["path", "file", "sha256"].includes(key),
      )
    ) {
      refuse("Unknown upload chunk option.");
    }
    if (
      !(request.file instanceof Blob) ||
      !request.file.size ||
      request.file.size > 8 * 1024 * 1024
    ) {
      refuse("Upload chunks must contain 1–8388608 bytes.");
    }
    if (
      typeof request.sha256 !== "string" ||
      !/^[0-9a-f]{64}$/.test(request.sha256)
    ) {
      refuse("Upload chunks require a SHA-256 digest.");
    }
    const publicPath = transport.operationRoutes.resolve("PUT", request.path);
    if (publicPath === null) {
      refuse("Uploads are not available in a public app.");
    }
    const response = await transport.sendOperation(publicPath, {
      method: "PUT",
      body: request.file,
      signal,
      headers: {
        "Content-Type": "application/octet-stream",
        "X-Lodge-SHA256": request.sha256,
      },
    });
    try {
      return await handleResponse<unknown>(response);
    } catch (error) {
      throw appApiFailure(error);
    }
  }
  for (const key of Object.keys(request)) {
    if (!["path", "file", "filename", "fields"].includes(key)) {
      refuse(`Unknown apiUpload option: ${key}`);
    }
  }
  if (request.path !== UPLOAD_PATH) {
    refuse(`Uploads are not available in a public app: ${String(request.path)}`);
  }
  if (request.fields !== undefined) {
    if (
      !request.fields ||
      typeof request.fields !== "object" ||
      Array.isArray(request.fields) ||
      Object.keys(request.fields as Record<string, unknown>).length > 0
    ) {
      refuse("Unknown apiUpload field.");
    }
  }
  if (!(request.file instanceof Blob)) {
    refuse("apiUpload requires a file.");
  }
  const filename = request.filename;
  if (
    typeof filename !== "string" ||
    !filename.trim() ||
    filename === "." ||
    filename === ".." ||
    /[\\/]/.test(filename)
  ) {
    refuse("apiUpload filename is not valid.");
  }
  const publicPath = transport.operationRoutes.resolve("POST", request.path);
  if (publicPath === null) {
    refuse("Uploads are not available in a public app.");
  }
  const body = new FormData();
  body.append("file", request.file, filename);
  const response = await transport.sendOperation(publicPath, {
    method: "POST",
    body,
    signal,
  });
  try {
    return await handleResponse<unknown>(response);
  } catch (error) {
    throw appApiFailure(error);
  }
}

/**
 * Forward allowlisted outbound fetches (such as ESPN link verification)
 * through the authenticated member's Lodge operation credential.
 */
export async function dispatchPublicAppFetch(
  transport: PublicAppTransport,
  rawArgs: unknown,
  signal: AbortSignal,
): Promise<unknown> {
  if (!rawArgs || typeof rawArgs !== "object" || Array.isArray(rawArgs)) {
    refuse("fetch options must be an object.");
  }
  const args = rawArgs as Record<string, unknown>;
  for (const key of Object.keys(args)) {
    if (!["url", "method", "headers", "body"].includes(key)) {
      refuse(`Unknown fetch option: ${key}`);
    }
  }
  if (typeof args.url !== "string" || !args.url.trim()) {
    refuse("fetch requires a url.");
  }
  const publicPath = transport.operationRoutes.resolve(
    "POST",
    "/app-workspaces/fetch",
  );
  if (publicPath === null) {
    refuse("Outbound requests are not available in a public app.");
  }
  const response = await transport.sendOperation(publicPath, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({
      url: args.url,
      method: args.method ?? "GET",
      headers: args.headers ?? {},
      body: args.body ?? null,
    }),
    signal,
  });
  try {
    return await handleResponse<unknown>(response);
  } catch (error) {
    throw appApiFailure(error);
  }
}
