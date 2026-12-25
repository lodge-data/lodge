import { describe, expect, it } from "vitest";
import { quantizeViewportTile, viewportTileKey } from "./networkViewportTiles";
import type { NetworkFilters } from "./types";

const filters: NetworkFilters = {
  min_mention_count: 1,
  entity_types: [],
  relationship_types: [],
  property_filters: [],
  center_entity_ids: [],
} as unknown as NetworkFilters;

describe("quantizeViewportTile", () => {
  it("keeps the 1-unit floor in the relational space", () => {
    const tile = quantizeViewportTile({
      minX: 0,
      minY: 0,
      maxX: 0.2,
      maxY: 0.2,
    });
    expect(tile.maxX - tile.minX).toBeGreaterThanOrEqual(1);
  });

  it("does not widen a city-level geographic viewport to a metro", () => {
    // 0.05 degrees is a city view. Under the relational 1-degree floor this
    // expanded to ~230 km and spent the whole node budget on the wrong scale.
    const tile = quantizeViewportTile(
      { minX: -86.6, minY: 34.7, maxX: -86.55, maxY: 34.75 },
      "lnglat",
    );
    expect(tile.maxX - tile.minX).toBeLessThan(0.1);
    expect(tile.maxY - tile.minY).toBeLessThan(0.1);
  });

  it("keeps a wrapped viewport wrapped instead of inverting it", () => {
    const tile = quantizeViewportTile(
      { minX: 170, minY: -20, maxX: -170, maxY: -10 },
      "lnglat",
    );
    expect(tile.minX).toBeGreaterThan(tile.maxX);
    expect(tile.minX).toBeGreaterThanOrEqual(-180);
    expect(tile.maxX).toBeLessThanOrEqual(180);
  });

  it("emits a whole-world viewport as a closed box, not a wrapped point", () => {
    // Wrapping both edges of a 360-degree tile collapses it to
    // minX === maxX === -180, which every geographic predicate reads as a
    // zero-width box: the pane opens on an empty map at world zoom.
    const tile = quantizeViewportTile(
      { minX: -180, minY: -85.05112878, maxX: 180, maxY: 85.05112878 },
      "lnglat",
    );
    expect(tile.minX).toBe(-180);
    expect(tile.maxX).toBe(180);
    expect(tile.minY).toBe(-90);
    expect(tile.maxY).toBe(90);
  });

  it("never grows a polar viewport past the pole", () => {
    const tile = quantizeViewportTile(
      { minX: -10, minY: 84, maxX: 10, maxY: 89 },
      "lnglat",
    );
    expect(tile.maxY).toBeLessThanOrEqual(90);
    expect(tile.minY).toBeGreaterThanOrEqual(-90);
  });
});

describe("viewportTileKey", () => {
  it("separates two facility-level viewports that round to the same km", () => {
    const near = { minX: -86.601, minY: 34.7, maxX: -86.6, maxY: 34.701 };
    const alsoNear = { minX: -86.6015, minY: 34.7, maxX: -86.6005, maxY: 34.701 };
    expect(viewportTileKey("p", filters, near, "lnglat")).not.toEqual(
      viewportTileKey("p", filters, alsoNear, "lnglat"),
    );
  });

  it("separates the two spaces at identical coordinates", () => {
    const tile = { minX: 0, minY: 0, maxX: 1, maxY: 1 };
    expect(viewportTileKey("p", filters, tile)).not.toEqual(
      viewportTileKey("p", filters, tile, "lnglat"),
    );
  });
});
