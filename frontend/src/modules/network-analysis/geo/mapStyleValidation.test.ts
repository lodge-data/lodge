import { MapStyleSchema, ResolvedMapStyleSchema } from "@loaders.gl/mvt";
import { describe, expect, it } from "vitest";

const style = {
  version: 8,
  metadata: { source: { attribution: ["Road data", "Terrain data"] } },
  sources: {
    basemap: {
      type: "vector",
      tiles: ["https://tiles.example/{z}/{x}/{y}.pbf"],
      maxzoom: 22,
    },
  },
  layers: [
    {
      id: "roads",
      type: "line",
      source: "basemap",
      "source-layer": "transportation",
      filter: ["==", ["get", "class"], "primary"],
      paint: { "line-color": "#334455", "line-width": ["get", "width"] },
    },
  ],
};

describe("map-style validation with the shipped Zod dependency", () => {
  it("preserves vector source, layer expressions, and open metadata", () => {
    expect(MapStyleSchema.parse(style)).toEqual(style);
    expect(ResolvedMapStyleSchema.parse(style)).toEqual(style);
  });

  it("rejects invalid layer IDs throughout a collection", () => {
    const result = MapStyleSchema.safeParse({
      ...style,
      layers: [{ id: 123 }, { id: null }, { type: "line" }],
    });
    expect(result.success).toBe(false);
    if (!result.success) {
      expect(result.error.issues.map((issue) => issue.path)).toEqual([
        ["layers", 0, "id"],
        ["layers", 1, "id"],
        ["layers", 2, "id"],
      ]);
    }
  });

  it("distinguishes a partial style from a resolved style", () => {
    expect(MapStyleSchema.parse({ version: 8 })).toEqual({ version: 8 });
    expect(ResolvedMapStyleSchema.safeParse({ version: 8 }).success).toBe(false);
  });
});
