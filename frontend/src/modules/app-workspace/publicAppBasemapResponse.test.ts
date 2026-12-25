import { describe, expect, it } from "vitest";
import { publicAppBasemapResponse } from "./publicAppBasemapResponse";
import { createPublicAppTransport, publicFrameFetch, PUBLIC_EMBED_PROJECT } from "./publicAppBridge";
import { styleOffOriginUrls } from "../network-analysis/geo/geoMapStyle";

const prefix = `/api/public-apps/exapp_${"a".repeat(48)}`;
const publicBase = `${prefix}/network/basemap/dark/source/`;
const privateBase = `/api/network/basemap/${PUBLIC_EMBED_PROJECT}/dark/source/`;
const path = `/network/basemap/${PUBLIC_EMBED_PROJECT}/dark/source/style/styles/dark`;

describe("public embedded basemap resources", () => {
  it("translates fetch-bearing style URLs, leaving foreign URLs for the audit to reject", async () => {
    const foreign = "/api/public-apps/other/network/basemap/dark/source/tilejson/map.json";
    const style = { version: 8, layers: [], sources: {
      ground: { type: "vector", url: publicBase + "tilejson/map.json", tiles: [publicBase + "{z}/{x}/{y}.pbf"], urls: [publicBase + "image.png"], attribution: publicBase + "credit" },
      foreign: { url: foreign },
    }, sprite: [{ id: "icons", url: publicBase + "sprite/icons" }], glyphs: publicBase + "glyphs/{fontstack}/{range}.pbf" };
    const response = await publicAppBasemapResponse(Response.json(style), path, prefix);
    const result = await response.json();
    expect(result.sources.ground.url).toBe(privateBase + "tilejson/map.json");
    expect(result.sources.ground.tiles).toEqual([privateBase + "{z}/{x}/{y}.pbf"]);
    expect(result.sources.ground.urls).toEqual([privateBase + "image.png"]);
    expect(result.sources.ground.attribution).toBe(style.sources.ground.attribution);
    expect(result.sources.foreign.url).toBe(foreign);
    expect(result.sprite[0].url).toBe(privateBase + "sprite/icons");
    expect(result.glyphs).toBe(privateBase + "glyphs/{fontstack}/{range}.pbf");
    expect(styleOffOriginUrls(result, privateBase.slice(0, -1))).toEqual([foreign]);
  });

  it("translates TileJSON templates without encoding placeholders", async () => {
    const result = await publicAppBasemapResponse(Response.json({ tiles: [publicBase + "{z}/{x}/{y}.pbf"] }), path.replace("/style/", "/tilejson/"), prefix);
    expect((await result.json()).tiles).toEqual([privateBase + "{z}/{x}/{y}.pbf"]);
  });

  it("runs a style read through the real public frame transport and style audit", async () => {
    const transport = createPublicAppTransport({ token: `exapp_${"a".repeat(48)}`, routes: [{ method: "GET", path: "/network/basemap/{style}/{source}/style/{path:path}", source_path: "/network/basemap/{project_id}/{style}/{source}/style/{path:path}" }], visitorId: null,
      fetchImpl: async (url) => {
        expect(url).toBe(publicBase + "style/styles/dark");
        return Response.json({ version: 8, layers: [], sources: { ground: { type: "vector", tiles: [publicBase + "{z}/{x}/{y}.pbf"] } } });
      },
    });
    const read = publicFrameFetch(transport);
    const response = await read(path, { method: "GET", headers: [], body: null }, new AbortController().signal);
    const style = await response.json();
    expect(styleOffOriginUrls(style, privateBase.slice(0, -1))).toEqual([]);
    expect(style.sources.ground.tiles).toEqual([privateBase + "{z}/{x}/{y}.pbf"]);
  });
});
