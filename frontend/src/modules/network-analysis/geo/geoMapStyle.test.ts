/**
 * The style document, and the audit that decides whether the pane will load it.
 *
 * The audit is the load-bearing part. A style whose URLs the server did not
 * rewrite draws a perfect map and talks to a CDN, which is the exact
 * disclosure the whole proxy exists to prevent and the one failure nobody
 * would ever see in a screenshot. Every case below is a way a rewriter can
 * miss one.
 */

import { readFileSync } from "node:fs";
import { resolve } from "node:path";

import {
  validateStyleMin,
  type StyleSpecification,
} from "@maplibre/maplibre-gl-style-spec";
import { afterAll, beforeAll, describe, expect, it } from "vitest";

import {
  absolutizeGeoStyle,
  basemapProjectPrefix,
  basemapStylePrefix,
  geoTerrainSource,
  maplibreDemEncoding,
  prepareGeoStyle,
  styleDocumentUrl,
  styleOffOriginUrls,
  GEO_TERRAIN_SOURCE_ID,
  type GeoStyleDocument,
  neutralizeDarkBasemap,
  styleBasemapLabels,
  DEFAULT_PLACE_LABEL_STYLE,
  ADMIN_LABEL_SIZE_FACTOR,
  BASEMAP_LABEL_OPACITY,
} from "./geoMapStyle";

const PROJECT = "11111111-1111-1111-1111-111111111111";
const SOURCE = "0123456789abcdef";
const PREFIX = basemapStylePrefix(PROJECT, "dark", SOURCE);

/*
 * ``documentOrigin`` reads ``globalThis.location``, which the node environment
 * this project tests in does not define -- deliberately: even the component
 * tests render through ``react-dom/server`` rather than a DOM. Stubbing the one
 * property that is read keeps that choice intact; pulling in jsdom for two
 * files would not.
 */
const ORIGIN = "https://lodge.example";
beforeAll(() => {
  (globalThis as { location?: unknown }).location = { origin: ORIGIN };
});
afterAll(() => {
  delete (globalThis as { location?: unknown }).location;
});

function styleWith(overrides: Partial<GeoStyleDocument>): GeoStyleDocument {
  return {
    version: 8,
    sources: {},
    layers: [],
    ...overrides,
  };
}

describe("basemapStylePrefix", () => {
  it("addresses this project, this style and this source token", () => {
    expect(PREFIX).toContain(`/network/basemap/${PROJECT}/dark/${SOURCE}`);
    expect(PREFIX.endsWith("/")).toBe(false);
  });

  it.each(["Dark", "-bad", "with space", ""])(
    "refuses the style id %s",
    (style) => {
      // A style id becomes a path segment. The validation lives in the tile
      // template builder and this reuses it rather than restating the pattern,
      // so the two can never drift apart.
      expect(() => basemapStylePrefix(PROJECT, style, SOURCE)).toThrow();
    },
  );

  it.each(["not-hex", "0123456789ABCDEF", "0123"])(
    "refuses the source token %s",
    (source) => {
      expect(() => basemapStylePrefix(PROJECT, "dark", source)).toThrow();
    },
  );
});

describe("styleDocumentUrl", () => {
  it("asks the proxy for the style rather than a tile host", () => {
    // The remainder is the style's own path upstream, which commonly has no
    // extension at all, so the pane cannot derive it and the configuration
    // route answers with it.
    expect(styleDocumentUrl(PROJECT, "dark", SOURCE, "styles/liberty")).toBe(
      `${PREFIX}/style/styles/liberty`,
    );
  });

  it("encodes a segment that would otherwise open a query", () => {
    // The value came from the server, but it is being pasted into a URL here,
    // and a raw ``?`` would turn the rest of the path into a query the proxy
    // never sees as a path.
    const url = styleDocumentUrl(PROJECT, "dark", SOURCE, "a?b/style");
    expect(url).not.toContain("?b");
    expect(url).toContain("a%3Fb/style");
  });
});

describe("basemapProjectPrefix", () => {
  it("is wide enough for the elevation style, which has its own token", () => {
    // The map fetches DEM tiles as well as ground tiles, and they live under a
    // different style and a different source. A request filter built on the
    // ground style's prefix alone would block the terrain and leave the map
    // flat with nothing but a console warning to say why.
    // Compared on the PATH: the request-guard prefix is absolute, because the
    // URLs it screens are resolved before comparison, while the style prefix
    // stays root-relative to match the document the server actually sends.
    const project = basemapProjectPrefix(PROJECT).replace(ORIGIN, "");
    expect(basemapStylePrefix(PROJECT, "terrain", SOURCE)).toContain(project);
    expect(PREFIX).toContain(project);
  });

  it("is still narrower than the origin", () => {
    // A source pointed at another project would be authorised server side and
    // would still be the wrong map.
    expect(
      basemapProjectPrefix("22222222-2222-2222-2222-222222222222"),
    ).not.toBe(basemapProjectPrefix(PROJECT));
  });
});

describe("styleOffOriginUrls", () => {
  it("passes a document the server rewrote completely", () => {
    const style = styleWith({
      sources: {
        openmaptiles: { type: "vector", tiles: [`${PREFIX}/{z}/{x}/{y}.pbf`] },
      },
      glyphs: `${PREFIX}/glyphs/{fontstack}/{range}.pbf`,
      sprite: `${PREFIX}/sprite`,
    });
    expect(styleOffOriginUrls(style, PREFIX)).toEqual([]);
  });

  it("catches a tile template still pointing at the CDN", () => {
    const style = styleWith({
      sources: {
        openmaptiles: {
          type: "vector",
          tiles: ["https://tiles.openfreemap.org/planet/{z}/{x}/{y}.pbf"],
        },
      },
    });
    expect(styleOffOriginUrls(style, PREFIX)).toHaveLength(1);
  });

  it("catches a TileJSON reference the server did not inline", () => {
    // ``url`` is a second indirection: the client would follow it and every
    // tile URL inside it would be the upstream's, with nothing in the style
    // document itself looking wrong.
    const style = styleWith({
      sources: { openmaptiles: { type: "vector", url: "https://cdn/tiles.json" } },
    });
    expect(styleOffOriginUrls(style, PREFIX)).toEqual([
      "https://cdn/tiles.json",
    ]);
  });

  it("catches unrewritten glyphs and sprites, which are not tiles", () => {
    // The two everyone forgets, because a map with proxied tiles LOOKS fully
    // proxied: the fonts and the icons are separate request kinds and they
    // leak the same viewport.
    const style = styleWith({
      glyphs: "https://cdn/fonts/{fontstack}/{range}.pbf",
      sprite: "https://cdn/sprite",
    });
    expect(styleOffOriginUrls(style, PREFIX)).toHaveLength(2);
  });

  it("checks every entry of the array sprite form", () => {
    const style = styleWith({
      sprite: [
        { id: "default", url: `${PREFIX}/sprite/default` },
        { id: "extra", url: "https://cdn/sprite/extra" },
      ],
    });
    expect(styleOffOriginUrls(style, PREFIX)).toEqual([
      "https://cdn/sprite/extra",
    ]);
  });

  it("leaves attribution alone, links and all", () => {
    // THE regression this file exists to hold. Every real published style
    // carries clickable credit links in `attribution`, and the server
    // preserves them verbatim because that link IS the licence. A check that
    // walked every string would refuse Liberty and Positron on first load and
    // name openstreetmap.org as the offender -- which reads like a bug in the
    // server's rewriter, is not one, and sends whoever debugs it into the
    // wrong codebase entirely.
    const style = styleWith({
      sources: {
        openmaptiles: {
          type: "vector",
          tiles: [`${PREFIX}/tiles/planet/{z}/{x}/{y}.pbf`],
          attribution:
            '<a href="https://openmaptiles.org/">OpenMapTiles</a> <a href="https://www.openstreetmap.org/copyright">OpenStreetMap contributors</a>',
        },
      },
    });
    expect(styleOffOriginUrls(style, PREFIX)).toEqual([]);
  });

  it("passes the two source shapes a real style mixes", () => {
    // Liberty carries a raster source with an inline `tiles` array AND a
    // vector source pointing at a TileJSON. They are rewritten by different
    // paths on the server, so a check that only understood one of them would
    // pass a document that leaks through the other -- and dropping the wrong
    // one silently loses either the shaded relief or the whole basemap.
    const style = styleWith({
      sources: {
        ne2_shaded: {
          type: "raster",
          tiles: [`${PREFIX}/tiles/natural_earth_2/{z}/{x}/{y}.png`],
        },
        openmaptiles: { type: "vector", url: `${PREFIX}/tilejson/planet` },
      },
      glyphs: `${PREFIX}/glyphs/fonts/{fontstack}/{range}.pbf`,
      // Extensionless on purpose: MapLibre appends .json, .png and @2x itself.
      sprite: `${PREFIX}/sprite/sprites/ofm_f384/ofm`,
    });
    expect(styleOffOriginUrls(style, PREFIX)).toEqual([]);
  });

  it("checks the array URL form the image and video sources use", () => {
    // A source class nobody thought about is a source class nobody rewrote.
    const style = styleWith({
      sources: { clip: { type: "video", urls: ["https://cdn/clip.mp4"] } },
    });
    expect(styleOffOriginUrls(style, PREFIX)).toEqual(["https://cdn/clip.mp4"]);
  });

  it("allows an inline data URI, which is bytes rather than a request", () => {
    const style = styleWith({ sprite: "data:image/png;base64,AAAA" });
    expect(styleOffOriginUrls(style, PREFIX)).toEqual([]);
  });

  it("refuses another project's proxy prefix", () => {
    const other = basemapStylePrefix(
      "22222222-2222-2222-2222-222222222222",
      "dark",
      SOURCE,
    );
    const style = styleWith({
      sources: { openmaptiles: { tiles: [`${other}/{z}/{x}/{y}.pbf`] } },
    });
    expect(styleOffOriginUrls(style, PREFIX)).toHaveLength(1);
  });
});

describe("maplibreDemEncoding", () => {
  it("maps each declared packing onto MapLibre's own name", () => {
    // Never sniffed. Terrain-RGB and Terrarium are both 8-bit RGB PNGs, so
    // reading one as the other does not fail -- it renders a different planet,
    // smoothly, with nothing about it looking wrong.
    expect(maplibreDemEncoding("terrarium")).toBe("terrarium");
    expect(maplibreDemEncoding("rgb")).toBe("mapbox");
  });
});

describe("geoTerrainSource", () => {
  const source = geoTerrainSource({
    projectId: PROJECT,
    style: "terrain",
    source: SOURCE,
    encoding: "terrarium",
    maxZoom: 12,
    tileSize: 256,
  });

  it("addresses the proxy on the image extension", () => {
    expect(source.tiles?.[0]).toContain(
      `/network/basemap/${PROJECT}/terrain/${SOURCE}/{z}/{x}/{y}.png`,
    );
  });

  it("carries the declared shape, so the map cannot ask past the source", () => {
    // Elevation sets routinely stop several levels short of the proxy's
    // ceiling, and a request past a source's maximum 404s for a whole
    // screenful at once, spending the shared per-project rate budget.
    expect(source.maxzoom).toBe(12);
    expect(source.encoding).toBe("terrarium");
  });
});

describe("prepareGeoStyle", () => {
  const upstream = styleWith({
    sources: { openmaptiles: { type: "vector", tiles: [] } },
    layers: [{ id: "background", type: "background" }],
  });

  it("adds the elevation source and points the terrain at it", () => {
    const prepared = prepareGeoStyle({
      style: upstream,
      terrain: { type: "raster-dem", tiles: ["x"] },
    });
    expect(prepared.sources[GEO_TERRAIN_SOURCE_ID]).toBeDefined();
    expect(prepared.terrain?.source).toBe(GEO_TERRAIN_SOURCE_ID);
  });

  it("removes a terrain block when no elevation source is configured", () => {
    // A style that shipped its own terrain block would otherwise leave
    // MapLibre asking a source we never injected for elevation, which fails as
    // a flat map plus a console error rather than as the honest "no elevation
    // is configured" the pane states.
    const withTerrain = styleWith({
      ...upstream,
      terrain: { source: "someone-elses-dem" },
    });
    expect(prepareGeoStyle({ style: withTerrain, terrain: null }).terrain).toBe(
      undefined,
    );
  });

  it("does not mutate the document it was given", () => {
    // The fetched document is held in state and handed to MapLibre, which
    // keeps references into it. Mutating in place would make a second call
    // operate on an already-modified style.
    prepareGeoStyle({ style: upstream, terrain: { type: "raster-dem" } });
    expect(upstream.sources[GEO_TERRAIN_SOURCE_ID]).toBeUndefined();
    expect(upstream.terrain).toBeUndefined();
  });
});


describe("absolutizeGeoStyle", () => {
  const origin = ORIGIN;

  it("preserves the placeholders in every template", () => {
    // THE TRAP. ``new URL(u, origin).toString()`` percent-encodes curly braces,
    // so a tile template becomes ``%7Bz%7D/%7Bx%7D/%7By%7D`` and a glyph range
    // becomes ``%7Bfontstack%7D``. MapLibre substitutes nothing into those and
    // requests them literally: absolute, well-formed, and addressing no tile
    // and no font that has ever existed. Concatenation is what keeps them.
    const style = absolutizeGeoStyle(
      styleWith({
        sources: {
          openmaptiles: { type: "vector", tiles: ["/api/x/{z}/{x}/{y}.pbf"] },
        },
        glyphs: "/api/x/glyphs/{fontstack}/{range}.pbf",
      }),
    );
    expect(style.sources.openmaptiles.tiles?.[0]).toBe(
      `${origin}/api/x/{z}/{x}/{y}.pbf`,
    );
    expect(style.glyphs).toBe(`${origin}/api/x/glyphs/{fontstack}/{range}.pbf`);
  });

  it("absolutizes the sprite, which MapLibre refuses in relative form", () => {
    // MapLibre rejects a relative sprite at style-parse time -- before the
    // request transform ever runs, so no guard can repair it later. The whole
    // reason this function exists.
    const style = absolutizeGeoStyle(
      styleWith({ sprite: "/api/x/sprite/sprites/ofm_f384/ofm" }),
    );
    expect(style.sprite).toBe(`${origin}/api/x/sprite/sprites/ofm_f384/ofm`);
  });

  it("absolutizes the video/image `urls` array the audit already walks", () => {
    // The two passes MUST walk the same fields. They did not: the audit checked
    // `sources[*].urls` and the absolutizer did not, so a video source would be
    // audited and then handed to MapLibre in the relative form it refuses --
    // the same shape as the sprite defect that rendered nothing. Both now share
    // one traversal, and this is the field that proved they had diverged.
    const style = absolutizeGeoStyle(
      styleWith({
        sources: {
          clip: { type: "video", urls: ["/api/x/a.mp4", "/api/x/b.webm"] },
        },
      }),
    );
    expect(style.sources.clip.urls).toEqual([
      `${ORIGIN}/api/x/a.mp4`,
      `${ORIGIN}/api/x/b.webm`,
    ]);
  });

  it("leaves inline bytes and already-absolute URLs untouched", () => {
    const style = absolutizeGeoStyle(
      styleWith({
        sources: { s: { type: "raster", tiles: ["data:image/png;base64,AAA"] } },
        glyphs: "https://lodge.example/glyphs/{fontstack}/{range}.pbf",
      }),
    );
    expect(style.sources.s.tiles?.[0]).toBe("data:image/png;base64,AAA");
    expect(style.glyphs).toBe(
      "https://lodge.example/glyphs/{fontstack}/{range}.pbf",
    );
  });
});

const QUIET = DEFAULT_PLACE_LABEL_STYLE;

describe("styleBasemapLabels", () => {
  const state = {
    id: "label_state",
    type: "symbol",
    layout: {
      "text-field": ["get", "name"],
      "text-size": ["interpolate", ["linear"], ["zoom"], 5, 10, 8, 14],
      "text-transform": "uppercase",
    },
    paint: { "text-color": "#333", "text-halo-color": "#fff", "text-halo-width": 1 },
  };
  const city = {
    id: "label_city",
    type: "symbol",
    layout: { "text-field": ["get", "name"], "text-size": 12 },
    paint: { "text-color": "#333" },
  };
  const street = {
    id: "highway-name-minor",
    type: "symbol",
    layout: { "text-field": ["get", "name"], "text-size": 10 },
    paint: { "text-color": "#333" },
  };
  const arrow = {
    id: "road_one_way_arrow",
    type: "symbol",
    layout: { "icon-image": "arrow" },
    paint: {},
  };

  it("pushes every label, place or street, behind the data", () => {
    const quiet = styleBasemapLabels(styleWith({ layers: [state, city, street, arrow] }), QUIET);
    expect(quiet.layers[0].paint).toMatchObject({
      "text-opacity": BASEMAP_LABEL_OPACITY,
      "text-halo-width": 0.5,
    });
    expect(quiet.layers[2].paint).toMatchObject({ "text-opacity": BASEMAP_LABEL_OPACITY });
    expect(quiet.layers[3]).toEqual(arrow);
    // A label that had no halo does not gain one.
    expect(quiet.layers[1].paint).toEqual({
      "text-color": "#333",
      "text-opacity": BASEMAP_LABEL_OPACITY,
    });
  });

  it("shrinks country and state names along their zoom curve, not cities", () => {
    const quiet = styleBasemapLabels(styleWith({ layers: [state, city] }), QUIET);
    expect(quiet.layers[0].layout?.["text-size"]).toEqual([
      "interpolate",
      ["linear"],
      ["zoom"],
      5,
      10 * ADMIN_LABEL_SIZE_FACTOR,
      8,
      14 * ADMIN_LABEL_SIZE_FACTOR,
    ]);
    expect(quiet.layers[1].layout?.["text-size"]).toBe(12);
  });

  it("hides every label when asked, leaving icon-only symbols drawn", () => {
    const hidden = styleBasemapLabels(
      styleWith({ layers: [state, street, arrow] }),
      { labels: "hidden", size: "normal" },
    );
    expect(hidden.layers[0].layout?.visibility).toBe("none");
    expect(hidden.layers[1].layout?.visibility).toBe("none");
    expect(hidden.layers[2]).toEqual(arrow);
  });

  it("draws normal labels as published, scaled only by the size", () => {
    const normal = styleBasemapLabels(
      styleWith({ layers: [state, city] }),
      { labels: "normal", size: "large" },
    );
    expect(normal.layers[0].paint).toEqual(state.paint);
    expect(normal.layers[1].layout?.["text-size"]).toBe(12 * 1.3);
  });

  it("leaves icon-only symbols alone", () => {
    const quiet = styleBasemapLabels(styleWith({ layers: [arrow] }), QUIET);
    expect(quiet.layers[0]).toEqual(arrow);
  });

  it("keeps the published Liberty style valid, on both themes", () => {
    const liberty = JSON.parse(
      readFileSync(
        resolve(
          __dirname,
          "../../../../../backend/tests/unit/fixtures/openfreemap_liberty_style.json",
        ),
        "utf8",
      ),
    ) as GeoStyleDocument;
    for (const style of [
      styleBasemapLabels(liberty, QUIET),
      styleBasemapLabels(neutralizeDarkBasemap(liberty), QUIET),
      styleBasemapLabels(liberty, { labels: "hidden", size: "normal" }),
      styleBasemapLabels(liberty, { labels: "normal", size: "large" }),
    ]) {
      const errors = validateStyleMin(style as unknown as StyleSpecification);
      expect(errors.map((error) => error.message)).toEqual([]);
    }
  });
});

describe("neutralizeDarkBasemap", () => {
  it("gives text a halo in the ground colour, not in its own", () => {
    const dark = neutralizeDarkBasemap(
      styleWith({
        layers: [
          {
            id: "label_state",
            type: "symbol",
            paint: { "text-color": "#333", "text-halo-color": "#fff" },
          },
        ],
      }),
    );
    const paint = dark.layers[0].paint as Record<string, string>;
    expect(paint["text-color"]).not.toBe(paint["text-halo-color"]);
  });
});
