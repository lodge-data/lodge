import { afterEach, describe, expect, it, vi } from "vitest";
import { sourceText } from "@/lib/i18n";

import {
  BASEMAP_UNAVAILABLE_MESSAGE,
  DEFAULT_BASEMAP_TILE_SIZE,
  basemapTileUrlTemplate,
  basemapUnavailableMessage,
  basemapUnavailableReason,
  fetchBasemapConfig,
  graticuleLines,
  graticuleStepDegrees,
  MAX_BASEMAP_ZOOM,
} from "./geoBasemap";

const SOURCE = "0123456789abcdef";


describe("basemapUnavailableReason", () => {
  it("names the deployment states the operator can act on", () => {
    expect(basemapUnavailableReason(409)).toBe("not_configured");
    expect(basemapUnavailableReason(403)).toBe("not_permitted");
    expect(basemapUnavailableReason(404)).toBe("unreachable");
  });

  it("does not tear the basemap down for a transient failure", () => {
    // A 429 from panning fast and a 502 blip are per-tile problems; latching
    // them would drop the whole basemap for the rest of the session.
    expect(basemapUnavailableReason(429)).toBeNull();
    expect(basemapUnavailableReason(502)).toBeNull();
    expect(basemapUnavailableReason(200)).toBeNull();
  });
});

describe("basemapTileUrlTemplate", () => {
  it("leaves the coordinate placeholders unexpanded", () => {
    // The placeholders must survive verbatim: MapLibre substitutes them
    // itself, and anything resolving this string through the URL parser on the
    // way would percent-encode the braces into ``%7Bz%7D`` -- a template that
    // looks like a URL, is requested literally, and matches no tile that has
    // ever existed.
    const template = basemapTileUrlTemplate("proj-1", "dark", SOURCE, "pbf");
    expect(template).toContain("/{z}/{x}/{y}.pbf");
    expect(template).toContain("/network/basemap/proj-1/dark/");
  });

  it("addresses the two payload classes separately", () => {
    // The proxy keys its cache on the payload class, so ground cover and
    // elevation are two pyramids even when a deployment points them at hosts
    // that look alike. A single address for both would let a warmed image
    // answer a vector request.
    expect(basemapTileUrlTemplate("proj-1", "terrain", SOURCE, "png")).not.toBe(
      basemapTileUrlTemplate("proj-1", "terrain", SOURCE, "pbf"),
    );
  });
});




describe("fetchBasemapConfig", () => {
  // The route is reached through ``apiFetch``, so the seam is the global
  // fetch rather than an injected one: that is what puts the pane's one
  // pre-tile request on the same cookie-refresh path as every other read.
  function stubFetch(handler: (url: string) => Response) {
    const mock = vi.fn(async (input: RequestInfo | URL) =>
      handler(String(input)),
    );
    vi.stubGlobal("fetch", mock);
    return mock;
  }

  function jsonResponse(body: unknown, status = 200) {
    return new Response(JSON.stringify(body), {
      status,
      headers: { "Content-Type": "application/json" },
    });
  }

  afterEach(() => {
    vi.unstubAllGlobals();
  });

  it("learns the token the tile URLs need", async () => {
    stubFetch(() =>
      jsonResponse({ style: "dark", source: SOURCE, reason: null }),
    );
    const config = await fetchBasemapConfig("proj-1", "dark");
    expect(config.source).toBe(SOURCE);
    expect(config.reason).toBeNull();
  });

  it("reports a deployment state instead of throwing", async () => {
    stubFetch(() =>
      jsonResponse({ style: "dark", source: null, reason: "not_configured" }),
    );
    const config = await fetchBasemapConfig("proj-1", "dark");
    expect(config.source).toBeNull();
    expect(config.reason).toBe("not_configured");
  });

  it("refuses a token it could not put in a path", async () => {
    // The token becomes a URL segment, so it is validated on the way in as
    // well as on the way out.
    stubFetch(() =>
      jsonResponse({ style: "dark", source: "../../etc", reason: null }),
    );
    const config = await fetchBasemapConfig("proj-1", "dark");
    expect(config.source).toBeNull();
    expect(config.reason).toBe("unreachable");
  });

  it("carries the proxy's reason for the style it asked about", async () => {
    // A deployment with a dark tile set and no light one is CONFIGURED, so
    // "no basemap is configured for this deployment" would send an operator
    // to the wrong place. The sentence naming the style is the whole point of
    // refusing instead of substituting the other style's tiles.
    stubFetch(() =>
      jsonResponse({
        style: "light",
        source: null,
        reason: "not_configured",
        detail:
          "no tile template is configured for basemap style 'light'; set " +
          "LODGE_BASEMAP_TILE_TEMPLATE_LIGHT for this deployment",
      }),
    );
    const config = await fetchBasemapConfig("proj-1", "light");
    expect(config.reason).toBe("not_configured");
    expect(basemapUnavailableMessage(config.reason!, config.detail)).toContain(
      "'light'",
    );
  });

  it("bounds the sentence it will render", async () => {
    stubFetch(() =>
      jsonResponse({
        style: "light",
        source: null,
        reason: "not_configured",
        detail: "x".repeat(5000),
      }),
    );
    const config = await fetchBasemapConfig("proj-1", "light");
    expect(config.detail!.length).toBeLessThanOrEqual(200);
  });

  it("says something usable when the proxy sends no sentence at all", async () => {
    stubFetch(() =>
      jsonResponse({ style: "light", source: null, reason: "not_configured" }),
    );
    const config = await fetchBasemapConfig("proj-1", "light");
    expect(config.detail).toBeNull();
    expect(basemapUnavailableMessage(config.reason!, config.detail)).toBe(
      sourceText(BASEMAP_UNAVAILABLE_MESSAGE.not_configured),
    );
  });

  it("carries the three facts a tile's bytes cannot state about themselves", async () => {
    stubFetch(() =>
      jsonResponse({
        style: "terrain",
        source: SOURCE,
        reason: null,
        detail: null,
        encoding: "terrarium",
        max_zoom: 15,
        tile_size: 512,
      }),
    );
    const config = await fetchBasemapConfig("proj-1", "terrain");
    expect(config.encoding).toBe("terrarium");
    expect(config.maxZoom).toBe(15);
    expect(config.tileSize).toBe(512);
  });

  it("refuses an elevation encoding it does not recognise", async () => {
    // The one place a default would be actively dangerous. Terrain-RGB and
    // Terrarium are both 8-bit RGB PNGs, so picking a decoder for an
    // unrecognised declaration renders a plausible landscape with the wrong
    // heights in the wrong places rather than failing. Null means the terrain
    // layer is not built at all, and the pane says the ground is flat.
    stubFetch(() =>
      jsonResponse({
        style: "terrain",
        source: SOURCE,
        reason: null,
        encoding: "mapbox-v2",
        max_zoom: 15,
        tile_size: 512,
      }),
    );
    expect((await fetchBasemapConfig("proj-1", "terrain")).encoding).toBeNull();
  });

  it("falls back to the safe shape when the proxy states none", async () => {
    // An older proxy, or one this build does not understand. Assuming 256 and
    // the proxy's own ceiling is the reading that asks for tiles that exist:
    // guessing 512 would ask one level too shallow everywhere.
    stubFetch(() =>
      jsonResponse({ style: "dark", source: SOURCE, reason: null }),
    );
    const config = await fetchBasemapConfig("proj-1", "dark");
    expect(config.tileSize).toBe(DEFAULT_BASEMAP_TILE_SIZE);
    expect(config.maxZoom).toBe(MAX_BASEMAP_ZOOM);
    expect(config.encoding).toBeNull();
  });

  it("never reports a level past what the proxy will serve", async () => {
    stubFetch(() =>
      jsonResponse({
        style: "dark",
        source: SOURCE,
        reason: null,
        max_zoom: 22,
        tile_size: 384,
      }),
    );
    const config = await fetchBasemapConfig("proj-1", "dark");
    expect(config.maxZoom).toBe(MAX_BASEMAP_ZOOM);
    // And a tile size that is not one a slippy scheme uses is not adopted.
    expect(config.tileSize).toBe(DEFAULT_BASEMAP_TILE_SIZE);
  });

  it("falls back to the graticule when the proxy cannot be reached", async () => {
    stubFetch(() => {
      throw new Error("offline");
    });
    const config = await fetchBasemapConfig("proj-1", "dark");
    expect(config.source).toBeNull();
    expect(config.reason).toBe("unreachable");
  });

  it("refreshes an expired session instead of dropping the map", async () => {
    // The pane can be open for hours. A 401 here used to resolve to
    // "not_permitted" and replace a working basemap with a graticule, while
    // every other read on the page silently refreshed and carried on.
    let configCalls = 0;
    const fetchMock = stubFetch((url) => {
      if (url.includes("/auth/refresh"))
        return new Response(null, { status: 200 });
      configCalls += 1;
      return configCalls === 1
        ? jsonResponse({ detail: "Not authenticated" }, 401)
        : jsonResponse({ style: "dark", source: SOURCE, reason: null });
    });

    const config = await fetchBasemapConfig("proj-1", "dark");

    expect(config.source).toBe(SOURCE);
    expect(config.reason).toBeNull();
    expect(
      fetchMock.mock.calls.some(([input]) =>
        String(input).includes("/auth/refresh"),
      ),
    ).toBe(true);
  });

  it("shows the operator a reason when the refresh also fails", async () => {
    stubFetch((url) =>
      url.includes("/auth/refresh")
        ? new Response(null, { status: 401 })
        : jsonResponse({ detail: "Not authenticated" }, 401),
    );
    const config = await fetchBasemapConfig("proj-1", "dark");
    expect(config.source).toBeNull();
    expect(config.reason).toBe("not_permitted");
  });
});

describe("graticule", () => {
  it("tightens the step as the camera zooms in", () => {
    expect(graticuleStepDegrees(0)).toBeGreaterThan(graticuleStepDegrees(6));
    expect(graticuleStepDegrees(6)).toBeGreaterThan(graticuleStepDegrees(14));
  });

  it("draws a continuous grid across the antimeridian", () => {
    const lines = graticuleLines(
      { minLon: 175, minLat: -5, maxLon: -175, maxLat: 5 },
      6,
      "dark",
    );
    const meridians = lines.filter((line) => line.source[0] === line.target[0]);
    expect(meridians.length).toBeGreaterThan(1);
    // Every emitted meridian is a legal longitude, not an unwrapped 185.
    for (const line of meridians) {
      expect(Math.abs(line.source[0])).toBeLessThanOrEqual(180);
    }
  });

  it("never asks for a latitude past the Mercator limit", () => {
    const lines = graticuleLines(
      { minLon: -10, minLat: -90, maxLon: 10, maxLat: 90 },
      2,
      "light",
    );
    for (const line of lines) {
      expect(Math.abs(line.source[1])).toBeLessThanOrEqual(85);
      expect(Math.abs(line.target[1])).toBeLessThanOrEqual(85);
    }
  });
});
