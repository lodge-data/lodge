import { BASE_URL } from "@/api/client";
import { basemapTileUrlTemplate } from "./geoBasemap";

export function basemapStylePrefix(
  projectId: string,
  style: string,
  source: string,
): string {
  const template = basemapTileUrlTemplate(projectId, style, source, "pbf");
  return template.slice(0, template.indexOf("/{z}/{x}/{y}."));
}

export function documentOrigin(): string {
  const embeddedOrigin = (
    globalThis as typeof globalThis & { __LODGE_EMBED_HOST_ORIGIN__?: unknown }
  ).__LODGE_EMBED_HOST_ORIGIN__;
  if (typeof embeddedOrigin === "string") return embeddedOrigin;
  return typeof globalThis.location === "undefined"
    ? ""
    : globalThis.location.origin;
}

export function basemapProjectPrefix(projectId: string): string {
  const path = `${BASE_URL}/network/basemap/${encodeURIComponent(projectId)}/`;
  const origin = documentOrigin();
  return origin && path.startsWith("/") ? `${origin}${path}` : path;
}

/** A project's overlay catalogue path on the API, relative to its base. The
 *  catalogue's tile and image paths are relative to it, so the fetch, every
 *  overlay URL and the request guard's prefix all come from this one rule. */
export function geoOverlayApiPath(projectId: string): string {
  return `/network/geo/overlays/${encodeURIComponent(projectId)}`;
}

/** The overlay proxy's prefix for a project, built by the same rule as the
 *  basemap's so the request guard compares like with like. */
export function geoOverlayProjectPrefix(projectId: string): string {
  const path = `${BASE_URL}${geoOverlayApiPath(projectId)}/`;
  const origin = documentOrigin();
  return origin && path.startsWith("/") ? `${origin}${path}` : path;
}
