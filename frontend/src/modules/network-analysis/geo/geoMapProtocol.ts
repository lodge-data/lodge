import {
  addProtocol,
  type GetResourceResponse,
  type RequestParameters,
} from "maplibre-gl";
import { defineSourceText } from "@/lib/i18n";


const EMBEDDED_BASEMAP_PROTOCOL = "lodge-basemap";
const EMBEDDED_BASEMAP_URL_PREFIX = `${EMBEDDED_BASEMAP_PROTOCOL}://fetch/`;

class EmbeddedBasemapRequestError extends Error {
  readonly status: number;
  readonly statusText: string;
  readonly url: string;

  constructor(response: Response, url: string) {
    super(
      `Embedded basemap request failed: ${response.statusText} (${response.status})`,
    );
    this.name = "EmbeddedBasemapRequestError";
    this.status = response.status;
    this.statusText = response.statusText;
    this.url = url;
  }
}

/**
 * MapLibre loads tile, sprite and glyph resources in its worker. The embedded
 * network frame's authenticated fetch bridge lives on the main thread, so an
 * ordinary HTTPS URL escapes that bridge and reaches the API without a Lodge
 * session. A custom protocol makes MapLibre send the resource request back to
 * the main thread, where global fetch is the private MessagePort transport.
 */
export function embeddedBasemapUrl(url: string): string {
  return `${EMBEDDED_BASEMAP_URL_PREFIX}${encodeURIComponent(url)}`;
}

export function decodeEmbeddedBasemapUrl(url: string): string {
  if (!url.startsWith(EMBEDDED_BASEMAP_URL_PREFIX)) {
    throw new Error(defineSourceText("Invalid embedded basemap protocol URL."));
  }
  return decodeURIComponent(url.slice(EMBEDDED_BASEMAP_URL_PREFIX.length));
}

function assertEmbeddedBasemapTarget(url: string, projectId: string): void {
  const hostOrigin = (
    globalThis as typeof globalThis & { __LODGE_EMBED_HOST_ORIGIN__?: unknown }
  ).__LODGE_EMBED_HOST_ORIGIN__;
  if (typeof hostOrigin !== "string") {
    throw new Error(defineSourceText("Embedded basemap transport is unavailable outside an embed."));
  }
  const target = new URL(url);
  const project = encodeURIComponent(projectId);
  // The basemap proxy and the overlay proxy, both this project's own paths.
  const allowed = [`/api/network/basemap/${project}/`, `/api/network/geo/overlays/${project}/`];
  if (
    target.origin !== hostOrigin ||
    !allowed.some((prefix) => target.pathname.startsWith(prefix))
  ) {
    throw new Error(defineSourceText("Embedded basemap transport rejected an unsupported URL."));
  }
}

export async function fetchEmbeddedBasemapResource(
  request: RequestParameters,
  abortController: AbortController,
  projectId: string,
): Promise<GetResourceResponse<unknown>> {
  const url = decodeEmbeddedBasemapUrl(request.url);
  assertEmbeddedBasemapTarget(url, projectId);
  const response = await globalThis.fetch(url, {
    method: request.method ?? "GET",
    body: request.body,
    headers: request.headers,
    credentials: request.credentials,
    cache: request.cache,
    referrerPolicy: request.referrerPolicy,
    signal: abortController.signal,
  });
  if (!response.ok) throw new EmbeddedBasemapRequestError(response, url);

  let data: unknown;
  if (request.type === "json") data = await response.json();
  else if (request.type === "string") data = await response.text();
  else data = await response.arrayBuffer();

  return {
    data,
    cacheControl: response.headers.get("Cache-Control") ?? undefined,
    expires: response.headers.get("Expires") ?? undefined,
    etag: response.headers.get("ETag") ?? undefined,
  };
}

let installed = false;

export function installEmbeddedBasemapProtocol(projectId: string): void {
  if (installed) return;
  addProtocol(EMBEDDED_BASEMAP_PROTOCOL, (request, abortController) =>
    fetchEmbeddedBasemapResource(request, abortController, projectId),
  );
  installed = true;
}
