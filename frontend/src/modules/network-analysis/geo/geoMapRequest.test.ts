/**
 * What MapLibre is allowed to fetch.
 *
 * The failure this prevents is the quiet one: a request that is passed through
 * unchanged still loads, the map still draws, and the analyst's viewport has
 * been handed to a third party. Blocking is the only correct answer, and a
 * transform that returns the URL "just so something renders" is the bug.
 */

import { afterAll, beforeAll, describe, expect, it, vi } from "vitest";

import { geoTransformRequest, GEO_BLOCKED_REQUEST_URL } from "./geoMapRequest";

const ORIGIN = "https://lodge.example";
const PREFIX = `${ORIGIN}/api/network/basemap/proj-1/`;

// See ``geoMapStyle.test.ts``: the origin is stubbed rather than a DOM
// environment introduced for one file.
beforeAll(() => {
  (globalThis as { location?: unknown }).location = { origin: ORIGIN };
});
afterAll(() => {
  delete (globalThis as { location?: unknown }).location;
});

describe("geoTransformRequest", () => {
  it("credentials a request that addresses the proxy", () => {
    // The proxy authorises EVERY request against the project role and the
    // project's export controls. Without the cookie and the environment
    // headers every tile comes back 401 and the map is blank.
    const request = geoTransformRequest(`${PREFIX}dark/abc/5/1/2.pbf`, PREFIX);
    expect(request?.credentials).toBe("include");
    expect(request?.headers).toBeDefined();
  });

  it("hands the headers over as a plain object", () => {
    // MapLibre posts these to its worker pool, and a ``Headers`` instance does
    // not survive the structured clone: the project and branch would arrive
    // empty and every tile would be authorised against the wrong environment.
    const request = geoTransformRequest(`${PREFIX}dark/abc/5/1/2.pbf`, PREFIX);
    expect(Object.getPrototypeOf(request?.headers ?? {})).toBe(
      Object.prototype,
    );
  });

  it("blocks a tile host outright rather than passing it through", () => {
    const onBlocked = vi.fn();
    const request = geoTransformRequest(
      "https://tiles.openfreemap.org/planet/5/1/2.pbf",
      PREFIX,
      onBlocked,
    );
    expect(request).toEqual({ url: GEO_BLOCKED_REQUEST_URL });
    expect(onBlocked).toHaveBeenCalledWith(
      "https://tiles.openfreemap.org/planet/5/1/2.pbf",
    );
  });

  it("blocks another project's basemap even though it is our own origin", () => {
    // Still our proxy, still authorised, and still the wrong map.
    expect(
      geoTransformRequest(
        "https://lodge.example/api/network/basemap/proj-2/dark/abc/5/1/2.pbf",
        PREFIX,
      ),
    ).toEqual({ url: GEO_BLOCKED_REQUEST_URL });
  });

  it("never attaches credentials to something it is blocking", () => {
    const request = geoTransformRequest("https://cdn.example/sprite.png", PREFIX);
    expect(request?.credentials).toBeUndefined();
    expect(request?.headers).toBeUndefined();
  });

  it("accepts the root-relative spelling of an address under the prefix", () => {
    // THE REGRESSION. The URLs reaching this guard do not share one shape and
    // cannot be made to: the style document is absolute (MapLibre rejects a
    // relative sprite), while the TileJSON the vector source dereferences is
    // root-relative, because the server emits it that way -- it does not know
    // the origin the browser reached it on.
    //
    // A guard comparing raw strings blocked every tile MapLibre asked for and
    // said nothing except a console warning. The map drew its background and
    // no geography at all.
    const origin = ORIGIN;
    const localPrefix = `${origin}/api/network/basemap/proj-1/`;
    const request = geoTransformRequest(
      "/api/network/basemap/proj-1/light/abc/tiles/planet/20260802_080001_pt/5/1/2.pbf",
      localPrefix,
    );
    expect(request?.credentials).toBe("include");
    expect(request?.url).toBe(
      `${origin}/api/network/basemap/proj-1/light/abc/tiles/planet/20260802_080001_pt/5/1/2.pbf`,
    );
  });

  it("routes an embedded basemap request through the main-frame protocol", () => {
    (
      globalThis as typeof globalThis & {
        __LODGE_EMBED_HOST_ORIGIN__?: string;
      }
    ).__LODGE_EMBED_HOST_ORIGIN__ = ORIGIN;
    try {
      const request = geoTransformRequest(`${PREFIX}dark/abc/5/1/2.pbf`, PREFIX);
      expect(request?.url).toBe(
        `lodge-basemap://fetch/${encodeURIComponent(`${PREFIX}dark/abc/5/1/2.pbf`)}`,
      );
    } finally {
      delete (
        globalThis as typeof globalThis & {
          __LODGE_EMBED_HOST_ORIGIN__?: string;
        }
      ).__LODGE_EMBED_HOST_ORIGIN__;
    }
  });

  it("still blocks a root-relative path outside the project", () => {
    // Resolving before comparing must widen the guard's TOLERANCE of spelling,
    // never its notion of what is inside the fence.
    const origin = ORIGIN;
    expect(
      geoTransformRequest(
        "/api/network/basemap/proj-2/light/abc/5/1/2.pbf",
        `${origin}/api/network/basemap/proj-1/`,
      ),
    ).toEqual({ url: GEO_BLOCKED_REQUEST_URL });
  });

  it("credentials an overlay tile under the second prefix and still blocks others", () => {
    const OVERLAYS = `${ORIGIN}/api/network/geo/overlays/proj-1/`;
    const onBlocked = vi.fn();
    const tile = geoTransformRequest(`${OVERLAYS}radar/abc123/4/3/6.png`, [PREFIX, OVERLAYS]);
    expect(tile?.credentials).toBe("include");
    const other = geoTransformRequest(
      `${ORIGIN}/api/network/geo/overlays/proj-2/radar/abc123/4/3/6.png`,
      [PREFIX, OVERLAYS],
      onBlocked,
    );
    expect(other).toEqual({ url: GEO_BLOCKED_REQUEST_URL });
    expect(onBlocked).toHaveBeenCalledTimes(1);
  });

  it("blocks a traversal that merely STARTS with the prefix", () => {
    // Resolving before comparing is strictly stronger than the raw string
    // compare it replaced, not just more tolerant of spelling. This string
    // starts with the prefix, so a `startsWith` on the raw text allowed it;
    // `new URL()` normalises the `..` segments away first, and what is left is
    // plainly outside the fence.
    const onBlocked = vi.fn();
    expect(
      geoTransformRequest(`${PREFIX}dark/abc/../../../evil.pbf`, PREFIX, onBlocked),
    ).toEqual({ url: GEO_BLOCKED_REQUEST_URL });
    expect(onBlocked).toHaveBeenCalled();
  });

  it("leaves bytes already in hand alone", () => {
    // MapLibre uses these for inline sprite images and its own worker
    // plumbing; rewriting them breaks both, and neither is a network request.
    expect(geoTransformRequest("data:image/png;base64,AAA", PREFIX)).toBeUndefined();
    expect(geoTransformRequest("blob:https://lodge.example/x", PREFIX)).toBeUndefined();
  });
});
