/**
 * What MapLibre is allowed to fetch, and with what.
 *
 * MapLibre issues its own requests -- tiles, glyph ranges, sprite sheets -- from
 * URLs inside the style document. Two things have to be true of every one of
 * them, and neither is true by default:
 *
 * 1. IT CARRIES OUR CREDENTIALS. The proxy authorises every single request
 *    against the caller's project role and the project's export controls, on a
 *    session cookie plus the project/branch environment headers. MapLibre sends
 *    a bare cross-origin-safe fetch unless told otherwise, so without this every
 *    tile would come back 401 and the map would be blank.
 *
 * 2. IT ADDRESSES THE PROXY. ``styleOffOriginUrls`` refuses a style document
 *    carrying a URL the server did not rewrite, so a leak cannot get in through
 *    the style. This is the second gate, on the request itself, and it exists
 *    because a style is not the only way a URL can appear -- a MapLibre release
 *    that adds a request kind, or any code that calls ``addSource`` later, would
 *    bypass the document audit entirely.
 *
 * A request that fails the second test is BLOCKED rather than passed through
 * without credentials. Passing it through is what a naive implementation does,
 * and it is the failure this module exists to prevent: the tile still loads, the
 * map still draws, and the analyst's viewport has been handed to a CDN.
 */

import { apiEnvironmentHeaders } from "@/api/client";

import { embeddedBasemapUrl } from "./geoMapProtocol";
import { documentOrigin } from "./geoMapStyle";

/** The subset of MapLibre's ``RequestParameters`` this module returns. Declared
 *  structurally so the transform is testable without a GL context. */
export interface GeoMapRequestParameters {
  url: string;
  credentials?: "include" | "same-origin";
  headers?: Record<string, string>;
}

/**
 * What a blocked request is rewritten to.
 *
 * An empty URL resolves against the document and fails to parse as a tile,
 * which surfaces as a missing tile rather than as a request to the third party.
 * MapLibre offers no way for a transform to REFUSE, so this is how a refusal is
 * spelled: the only alternative the API leaves is returning the URL unchanged,
 * which is the disclosure.
 */
export const GEO_BLOCKED_REQUEST_URL = "";

/**
 * The transform MapLibre is constructed with.
 *
 * ``prefix`` is the style's own proxy prefix, from ``basemapStylePrefix``: not
 * merely our origin, but this project's, this style's and this source token's
 * path. A URL under a different project would still be authorised server side,
 * but it would not be the map this pane is drawing.
 */
export function geoTransformRequest(
  url: string,
  prefix: string | readonly string[],
  onBlocked?: (url: string) => void,
): GeoMapRequestParameters | undefined {
  // The basemap proxy and, beside it, the overlay proxy: both are this
  // project's paths on this API, both credentialed the same way.
  const prefixes = typeof prefix === "string" ? [prefix] : prefix;
  // Bytes already in hand. MapLibre uses these for inline sprite images and for
  // its own worker plumbing, and rewriting them would break both.
  if (url.startsWith("data:") || url.startsWith("blob:")) return undefined;

  // RESOLVED BEFORE COMPARING, because the URLs arriving here do not share one
  // shape and cannot be made to. They come from at least four producers: the
  // style document (absolute, since MapLibre rejects a relative sprite), the
  // TileJSON the vector source dereferences (root-relative -- the server emits
  // it that way because it does not know this origin), the elevation source
  // this pane composes itself, and anything a later ``addSource`` introduces.
  //
  // Comparing raw strings would mean every one of those has to independently
  // agree on a spelling, and the failure when one does not is silent: the
  // request is blocked and that part of the map simply never draws. Resolving
  // first makes the guard answer the question it actually means -- is this
  // address under this project's proxy -- rather than a question about text.
  //
  // Safe against the ``{z}/{x}/{y}`` encoding trap that makes URL parsing wrong
  // in ``absolutizeGeoStyle``: MapLibre expands every template before it
  // requests, so nothing reaching here still carries a placeholder.
  // With no document there is no origin to resolve against -- and also no
  // MapLibre and no request, so the raw comparison is the whole answer. The
  // prefix is built by the same rule, so both stay root-relative together.
  const origin = documentOrigin();
  let resolved = url;
  if (origin) {
    try {
      resolved = new URL(url, origin).toString();
    } catch {
      // Unparseable is not "allowed by default".
      onBlocked?.(url);
      return { url: GEO_BLOCKED_REQUEST_URL };
    }
  }

  if (prefixes.some((allowed) => resolved.startsWith(allowed))) {
    // Flattened to a plain object: MapLibre hands the headers to its worker
    // pool, and a ``Headers`` instance does not survive being posted across a
    // worker boundary -- the project and branch would arrive as an empty
    // object and every tile would be authorised against the wrong environment.
    const headers: Record<string, string> = {};
    apiEnvironmentHeaders().forEach((value, name) => {
      headers[name] = value;
    });
    const embeddedOrigin = (
      globalThis as typeof globalThis & { __LODGE_EMBED_HOST_ORIGIN__?: unknown }
    ).__LODGE_EMBED_HOST_ORIGIN__;
    return {
      url:
        typeof embeddedOrigin === "string"
          ? embeddedBasemapUrl(resolved)
          : resolved,
      credentials: "include",
      headers,
    };
  }
  onBlocked?.(url);
  return { url: GEO_BLOCKED_REQUEST_URL };
}
