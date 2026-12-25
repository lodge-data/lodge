import { describe, expect, it } from "vitest";
import { buildGraphParams, buildBinaryGraphParams, buildBinaryOverviewGraphParams, buildBinaryIdsGraphParams, buildGeoBinaryGraphParams, filtersEqual, isBinaryClientSidePatch, GEO_WORLD_VIEWPORT } from "./networkGraphParams";
import { viewportTileKey } from "./networkViewportTiles";
import type { NetworkFilters } from "./types";
const base: NetworkFilters = { entity_types: [], relationship_types: [], min_mention_count: 1, max_nodes: 10_000, center_entity_ids: [], hops: 2 };
describe("graph layers", () => {
  it("preserves legacy default URLs and treats an explicit world as equal", () => {
    expect(buildGraphParams("p", base).has("layer")).toBe(false);
    expect(filtersEqual(base, { ...base, layer: "world" })).toBe(true);
  });
  it.each(["operational", "all"] as const)("propagates %s through every graph format", (layer) => {
    const filters = { ...base, layer };
    const queries = [buildGraphParams("p", filters), buildBinaryGraphParams("p", filters), buildBinaryOverviewGraphParams("p", filters), buildBinaryIdsGraphParams("p", filters), buildGeoBinaryGraphParams("p", filters, GEO_WORLD_VIEWPORT)];
    for (const params of queries) expect(params.get("layer")).toBe(layer);
    expect(filtersEqual(base, filters)).toBe(false);
    expect(isBinaryClientSidePatch({ layer })).toBe(false);
    expect(viewportTileKey("p", base, GEO_WORLD_VIEWPORT)).not.toBe(viewportTileKey("p", filters, GEO_WORLD_VIEWPORT));
  });
});
