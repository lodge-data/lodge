import { describe, expect, it } from "vitest";
import {
  commitDraft,
  deleteZoneVertex,
  MAX_DRAWN_ZONES,
  MAX_ZONE_VERTICES,
  moveZoneVertex,
  nextZoneName,
  renameZone,
  setZoneTone,
  toggleZoneFilter,
  zoneContainingPoint,
  zoneGeoJson,
} from "./zones";
import type { DrawnPolygon, LngLat } from "./types";

const TRIANGLE: LngLat[] = [
  [0, 0],
  [2, 0],
  [1, 2],
];

function zone(overrides: Partial<DrawnPolygon> = {}): DrawnPolygon {
  return {
    id: "zone-1",
    name: "Region 1",
    geometry: { type: "Polygon", coordinates: [[...TRIANGLE, TRIANGLE[0]]] },
    use_as_filter: true,
    ...overrides,
  };
}

describe("commitDraft", () => {
  it("closes a draft into a zone", () => {
    const result = commitDraft([], TRIANGLE);
    expect(result.error).toBeNull();
    expect(result.zones).toHaveLength(1);
    const ring = result.zones[0].geometry.coordinates[0];
    expect(ring).toHaveLength(4);
    expect(ring[0]).toEqual(ring[3]);
  });

  it("refuses a self-intersecting draft rather than persisting it", () => {
    const bowtie: LngLat[] = [
      [0, 0],
      [1, 1],
      [1, 0],
      [0, 1],
    ];
    const result = commitDraft([], bowtie);
    expect(result.zones).toHaveLength(0);
    expect(result.error).toMatch(/crosses itself/);
  });

  it("refuses once the pane is full", () => {
    const full = Array.from({ length: MAX_DRAWN_ZONES }, (_, i) =>
      zone({ id: `zone-${i}` }),
    );
    const result = commitDraft(full, TRIANGLE);
    expect(result.zones).toHaveLength(MAX_DRAWN_ZONES);
    expect(result.error).toMatch(new RegExp(String(MAX_DRAWN_ZONES)));
  });

  it("refuses a draft above the persisted vertex bound", () => {
    const big: LngLat[] = Array.from(
      { length: MAX_ZONE_VERTICES + 1 },
      (_, i) => [i * 0.001, 0],
    );
    expect(commitDraft([], big).error).toMatch(/limited to/);
  });
});

describe("nextZoneName", () => {
  it("skips a name already taken", () => {
    expect(nextZoneName([zone({ name: "Region 2" })])).toBe("Region 3");
  });
});

describe("moveZoneVertex", () => {
  it("moves a corner", () => {
    const result = moveZoneVertex([zone()], "zone-1", 2, [1, 5]);
    expect(result.error).toBeNull();
    expect(result.zones[0].geometry.coordinates[0][2]).toEqual([1, 5]);
  });

  it("keeps the ring closed after moving the first corner", () => {
    const result = moveZoneVertex([zone()], "zone-1", 0, [-1, -1]);
    const ring = result.zones[0].geometry.coordinates[0];
    expect(ring[0]).toEqual([-1, -1]);
    expect(ring[ring.length - 1]).toEqual([-1, -1]);
  });

  it("refuses a move that would cross the ring", () => {
    const square = zone({
      geometry: {
        type: "Polygon",
        coordinates: [
          [
            [0, 0],
            [2, 0],
            [2, 2],
            [0, 2],
            [0, 0],
          ],
        ],
      },
    });
    const result = moveZoneVertex([square], "zone-1", 2, [-1, 1]);
    expect(result.error).toMatch(/crosses itself/);
    expect(result.zones[0].geometry.coordinates[0][2]).toEqual([2, 2]);
  });

  it("refuses an index that no longer exists", () => {
    expect(moveZoneVertex([zone()], "zone-1", 9, [0, 0]).error).toMatch(/corner/);
  });
});

describe("deleteZoneVertex", () => {
  it("refuses to take a region below three corners", () => {
    const result = deleteZoneVertex([zone()], "zone-1", 0);
    expect(result.error).toMatch(/at least three corners/);
  });

  it("removes a corner from a square", () => {
    const square = zone({
      geometry: {
        type: "Polygon",
        coordinates: [
          [
            [0, 0],
            [2, 0],
            [2, 2],
            [0, 2],
            [0, 0],
          ],
        ],
      },
    });
    const result = deleteZoneVertex([square], "zone-1", 3);
    expect(result.error).toBeNull();
    expect(result.zones[0].geometry.coordinates[0]).toHaveLength(4);
  });
});

describe("renameZone / toggleZoneFilter", () => {
  it("refuses an empty name", () => {
    expect(renameZone([zone()], "zone-1", "   ").error).toMatch(/needs a name/);
  });

  it("flips the filter flag", () => {
    expect(toggleZoneFilter([zone()], "zone-1").zones[0].use_as_filter).toBe(false);
  });

  it("changes one region color without touching its geometry", () => {
    const original = zone();
    const result = setZoneTone([original], original.id, "blue");
    expect(result.zones[0].tone).toBe("blue");
    expect(result.zones[0].geometry).toBe(original.geometry);
  });
});

describe("zoneGeoJson", () => {
  it("is a GeoJSON Polygon ready for the request body", () => {
    expect(zoneGeoJson(zone())).toEqual({
      type: "Polygon",
      coordinates: [[...TRIANGLE, TRIANGLE[0]]],
    });
  });
});

describe("zoneContainingPoint", () => {
  it("selects a region through empty ground without making its fill pickable", () => {
    expect(zoneContainingPoint([zone()], [1, 0.5])?.id).toBe("zone-1");
    expect(zoneContainingPoint([zone()], [3, 3])).toBeNull();
  });

  it("returns the last drawn region when regions overlap", () => {
    expect(zoneContainingPoint([
      zone({ id: "under" }),
      zone({ id: "top" }),
    ], [1, 0.5])?.id).toBe("top");
  });
});
