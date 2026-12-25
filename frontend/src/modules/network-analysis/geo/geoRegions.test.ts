import { describe, expect, it } from "vitest";

import { geoCountText } from "./geoClusters";
import type { GeoScene } from "./geoScene";
import {
  countEntitiesByRegion,
  indexRegionBoundaries,
  mixedBoundaries,
  featureLabelAnchor,
  normalizeRegionName,
  regionEntityIndex,
  regionEntityValues,
  regionFillColorExpression,
  regionKindsFor,
  regionValueFillColorExpression,
  regionLabelCollection,
  regionValueText,
  splitCountries,
  type RegionCollection,
} from "./geoRegions";

const square = (id: string, x: number, y: number, size = 10): RegionCollection["features"][number] => ({
  type: "Feature",
  properties: { id, name: id, country: id },
  geometry: {
    type: "Polygon",
    coordinates: [[[x, y], [x + size, y], [x + size, y + size], [x, y + size], [x, y]]],
  },
});

function scene(points: Array<[number, number]>, radii?: number[]): GeoScene {
  const nodePositions = new Float64Array(points.length * 3);
  points.forEach(([lon, lat], i) => {
    nodePositions[i * 3] = lon;
    nodePositions[i * 3 + 1] = lat;
  });
  return {
    nodeCount: points.length,
    nodePositions,
    nodeRadii: Float32Array.from(radii ?? points.map(() => 4)),
    nodeMarkRadii: Float32Array.from(radii ?? points.map(() => 4)),
  } as unknown as GeoScene;
}

describe("countEntitiesByRegion", () => {
  const boundaries = indexRegionBoundaries("country", {
    type: "FeatureCollection",
    features: [square("A", 0, 0), square("B", 20, 0)],
  });

  it("counts placed entities per region and reports the unassigned", () => {
    const counts = countEntitiesByRegion(
      scene([[5, 5], [6, 6], [25, 5], [50, 50]]),
      boundaries,
    );
    expect(counts.members.get("A")).toEqual([0, 1]);
    expect(counts.members.get("B")).toEqual([2]);
    expect(counts.unassigned).toBe(1);
    expect(counts.max).toBe(2);
  });

  it("ignores hidden and filtered nodes, which the scene bakes with radius 0", () => {
    const counts = countEntitiesByRegion(scene([[5, 5], [6, 6]], [4, 0]), boundaries);
    expect(counts.members.get("A")).toEqual([0]);
  });

  it("indexes regions by the degrees of longitude they span", () => {
    // A is at 0..10 E, B at 20..30 E: a node at 5 E only ever meets A.
    expect(boundaries.lonBuckets[180 + 5]).toEqual([0]);
    expect(boundaries.lonBuckets[180 + 25]).toEqual([1]);
    expect(boundaries.lonBuckets[180 + 15]).toEqual([]);
  });

  it("reports how many entities were counted at all", () => {
    const counts = countEntitiesByRegion(scene([[5, 5], [25, 5], [50, 50]]), boundaries);
    expect(counts.counted).toBe(2);
    expect(counts.unassigned).toBe(1);
  });
});

describe("regionKindsFor", () => {
  it("follows the zoom only on auto, and needs both sets for mixed", () => {
    expect(regionKindsFor("auto", 2)).toEqual(["country"]);
    expect(regionKindsFor("auto", 6)).toEqual(["state"]);
    expect(regionKindsFor("country", 9)).toEqual(["country"]);
    expect(regionKindsFor("state", 1)).toEqual(["state"]);
    expect(regionKindsFor("mixed", 1)).toEqual(["country", "state"]);
  });
});

describe("mixed level", () => {
  // Countries A (0..10) and B (20..30); A is split into states A1 (0..5) and A2 (5..10).
  const countries = indexRegionBoundaries("country", {
    type: "FeatureCollection",
    features: [square("A", 0, 0), square("B", 20, 0)],
  });
  const states = indexRegionBoundaries("state", {
    type: "FeatureCollection",
    features: [
      { ...square("A1", 0, 0, 5), properties: { id: "A1", name: "A1", country: "A" } },
      { ...square("A2", 5, 0, 5), properties: { id: "A2", name: "A2", country: "A" } },
      { ...square("B1", 20, 0, 10), properties: { id: "B1", name: "B1", country: "B" } },
    ],
  });

  it("splits the busiest countries into states and keeps the rest whole", () => {
    const busy = scene([[2, 2], [7, 2], [8, 3], [25, 5]]);
    const split = splitCountries(countEntitiesByRegion(busy, countries));
    expect(split).toEqual(new Set(["A", "B"]));
    // B holds one of four: below the share, but the busiest rule only names A.
    const quiet = scene([[2, 2], [7, 2], [8, 3], [8, 4], [9, 4], [25, 5]]);
    expect(splitCountries(countEntitiesByRegion(quiet, countries))).toEqual(new Set(["A"]));
    const mixed = mixedBoundaries(countries, states, new Set(["A"]));
    expect(mixed.collection.features.map((f) => f.properties.id)).toEqual(["B", "A1", "A2"]);
    const counts = countEntitiesByRegion(quiet, mixed);
    expect(counts.members.get("A1")).toEqual([0]);
    expect(counts.members.get("A2")).toEqual([1, 2, 3, 4]);
    expect(counts.members.get("B")).toEqual([5]);
  });
});

describe("regionFillColorExpression", () => {
  it("reads the count from feature state and puts the densest region at the ramp top", () => {
    const expression = regionFillColorExpression(100) as unknown[];
    expect(expression[0]).toBe("interpolate");
    expect(JSON.stringify(expression[2])).toContain('"feature-state","count"');
    // The last stop sits at ln(1 + max).
    expect(expression[expression.length - 2]).toBeCloseTo(Math.log1p(100), 6);
  });
});

describe("count labels", () => {
  it("anchors a region's number at the centroid of its largest ring", () => {
    const mainland = square("F", 0, 40, 10);
    const island = square("G", 50, -5, 2);
    const feature: RegionCollection["features"][number] = {
      ...mainland,
      geometry: {
        type: "MultiPolygon",
        coordinates: [
          mainland.geometry.coordinates as [number, number][][],
          island.geometry.coordinates as [number, number][][],
        ],
      },
    };
    expect(featureLabelAnchor(feature)).toEqual([5, 45]);
  });

  it("writes one label per counted region and none for the empty ones", () => {
    const boundaries = indexRegionBoundaries("country", {
      type: "FeatureCollection",
      features: [square("A", 0, 0), square("B", 20, 0)],
    });
    const counts = countEntitiesByRegion(scene([[5, 5], [6, 6]]), boundaries);
    const labels = regionLabelCollection(boundaries, counts, null);
    expect(labels.features).toEqual([
      {
        type: "Feature",
        geometry: { type: "Point", coordinates: [5, 5] },
        properties: { id: "A", label: "2" },
      },
    ]);
  });
});


// --- keyed regions: a region stands for the entity of one type inside it ---

/** A scene whose nodes also carry an entity type and a label. */
function typedScene(
  nodes: Array<{ at: [number, number] | null; type: string; label: string }>,
): GeoScene {
  const placed = nodes.map((n) => n.at ?? [Number.NaN, Number.NaN]);
  const base = scene(placed as Array<[number, number]>);
  return {
    ...base,
    getNodeId: (index: number) => `id-${index}`,
    getNodeEntityType: (index: number) => nodes[index]!.type,
    getNodeLabel: (index: number) => nodes[index]!.label,
  } as unknown as GeoScene;
}

const keyedBoundaries = () =>
  indexRegionBoundaries("country", {
    type: "FeatureCollection",
    features: [square("FRA", 0, 0), square("CIV", 20, 0), square("PHL", 40, 0)],
  });

describe("regionEntityIndex", () => {
  it("keys a region to the entity of the type whose point lies inside it", () => {
    const s = typedScene([
      { at: [5, 5], type: "country", label: "France" },
      { at: [6, 6], type: "natural_hazard", label: "Storm" }, // inside FRA, wrong type
    ]);
    const b = keyedBoundaries();
    const keyed = regionEntityIndex(s, countEntitiesByRegion(s, b), b, "country");
    expect(keyed.get("FRA")).toBe(0);
    expect(keyed.has("CIV")).toBe(false);
  });

  it("falls back to the entity whose name matches when the centroid is at sea", () => {
    // The archipelago's centroid (at 99,99) is inside no region; its name still keys it.
    const s = typedScene([{ at: [99, 99], type: "country", label: "Philippines" }]);
    const b = indexRegionBoundaries("country", {
      type: "FeatureCollection",
      features: [{ ...square("PHL", 40, 0), properties: { id: "PHL", name: "Philippines", country: "PHL" } }],
    });
    const keyed = regionEntityIndex(s, countEntitiesByRegion(s, b), b, "country");
    expect(keyed.get("PHL")).toBe(0);
  });

  it("matches names across accents and punctuation", () => {
    const s = typedScene([{ at: null, type: "country", label: "Cote d'Ivoire" }]);
    const b = indexRegionBoundaries("country", {
      type: "FeatureCollection",
      features: [{ ...square("CIV", 20, 0), properties: { id: "CIV", name: "Côte d’Ivoire", country: "CIV" } }],
    });
    const keyed = regionEntityIndex(s, countEntitiesByRegion(s, b), b, "country");
    expect(keyed.get("CIV")).toBe(0);
    expect(normalizeRegionName("Côte d’Ivoire")).toBe(normalizeRegionName("Cote d'Ivoire"));
  });

  it("prefers the point inside over a same-named entity elsewhere", () => {
    const s = typedScene([
      { at: [5, 5], type: "country", label: "Not France" },
      { at: null, type: "country", label: "France" },
    ]);
    const b = keyedBoundaries();
    const keyed = regionEntityIndex(s, countEntitiesByRegion(s, b), b, "country");
    expect(keyed.get("FRA")).toBe(0);
  });
});

describe("regionEntityValues", () => {
  it("reads each keyed entity's value and the range, skipping NaN", () => {
    const keyed = new Map([["FRA", 0], ["CIV", 1], ["PHL", 2]]);
    const value = [74, Number.NaN, 12];
    const out = regionEntityValues(keyed, (i) => value[i]!);
    expect([...out.values]).toEqual([["FRA", 74], ["PHL", 12]]);
    expect(out.min).toBe(12);
    expect(out.max).toBe(74);
  });

  it("is empty with a zero range when no entity has a value", () => {
    const out = regionEntityValues(new Map([["FRA", 0]]), () => Number.NaN);
    expect(out.values.size).toBe(0);
    expect([out.min, out.max]).toEqual([0, 0]);
  });
});

describe("regionValueFillColorExpression", () => {
  it("interpolates linearly over the property's range from feature state", () => {
    const expr = regionValueFillColorExpression(10, 90) as unknown[];
    expect(expr[0]).toBe("interpolate");
    expect(expr[2]).toEqual(["coalesce", ["feature-state", "value"], 10]);
    const stops = expr.slice(3).filter((_, i) => i % 2 === 0) as number[];
    expect(stops[0]).toBe(10);
    expect(stops[stops.length - 1]).toBe(90);
  });

  it("paints the ramp's top for a degenerate range", () => {
    expect(regionValueFillColorExpression(5, 5)[0]).toBe("literal");
  });
});

describe("value labels", () => {
  it("writes each valued region's value at its anchor", () => {
    const b = keyedBoundaries();
    const counts = countEntitiesByRegion(scene([]), b);
    const labels = regionLabelCollection(b, counts, {
      values: new Map([["FRA", 74], ["PHL", 12.345]]),
      min: 12.345,
      max: 74,
    });
    expect(labels.features.map((f) => f.properties)).toEqual([
      { id: "FRA", label: "74" },
      { id: "PHL", label: "12.3" },
    ]);
  });

  it("formats values the way an operator reads them", () => {
    expect(regionValueText(74)).toBe("74");
    expect(regionValueText(12.345)).toBe("12.3");
    // Thousands compact the way counts do, so a score of 1500 never overflows its region.
    expect(regionValueText(1500)).toBe(geoCountText(1500));
    expect(regionValueText(1500)).not.toBe("1500");
  });
});
