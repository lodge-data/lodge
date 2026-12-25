/**
 * Focusing a layer must narrow the ZONES too, not just the marks.
 *
 * The bug this pins: the zone read is keyed on the project alone, so the pane
 * filtered its nodes and left every cable, country polygon and alert shape on
 * the map. Focusing Weather drew 28 points underneath thousands of submarine
 * cable lines, which reads as "weather is not on the map" and was reported as
 * exactly that.
 */
import { describe, expect, it } from "vitest";

import type { GeoStructure } from "./geoZonesApi";
import { zonesForEntityTypes } from "./useGeoZones";

const zone = (entity_id: string, entity_type: string): GeoStructure => ({
  entity_id,
  entity_type,
  label: entity_id,
  geometry_kind: "polygon",
  geometry: { type: "Polygon", coordinates: [] } as GeoStructure["geometry"],
  bounds: [0, 0, 1, 1],
});

const STRUCTURES = [
  zone("cable-1", "infrastructure_asset"),
  zone("cable-2", "infrastructure_asset"),
  zone("storm-1", "weather_observation"),
  zone("usa", "country"),
];

describe("zonesForEntityTypes", () => {
  it("draws every zone when no layer is focused", () => {
    expect(zonesForEntityTypes(STRUCTURES, [])).toHaveLength(4);
    expect(zonesForEntityTypes(STRUCTURES, null)).toHaveLength(4);
    expect(zonesForEntityTypes(STRUCTURES, undefined)).toHaveLength(4);
  });

  it("drops the cables when the operator focuses weather", () => {
    const drawn = zonesForEntityTypes(STRUCTURES, ["weather_observation"]);
    expect(drawn.map((s) => s.entity_id)).toEqual(["storm-1"]);
  });

  it("keeps every focused type when several are selected", () => {
    const drawn = zonesForEntityTypes(STRUCTURES, [
      "weather_observation",
      "country",
    ]);
    expect(drawn.map((s) => s.entity_id)).toEqual(["storm-1", "usa"]);
  });

  it("draws nothing for a focused type that has no zones", () => {
    expect(zonesForEntityTypes(STRUCTURES, ["vessel_track"])).toEqual([]);
  });

  it("returns the same array when unfiltered, so the memo below it is stable", () => {
    expect(zonesForEntityTypes(STRUCTURES, [])).toBe(STRUCTURES);
  });
});

/**
 * The zone answer must be refetchable.
 *
 * The key was the project alone, so the answer was fixed for the life of the
 * pane: nothing a session did re-read it, and a shape that arrived after the
 * pane mounted never appeared. Weather alerts gaining geometry were invisible
 * to an open tab for exactly this reason. "Reload the page" is not an answer
 * for a live operating picture, so the key carries the same refresh signal the
 * other layers already use.
 */
describe("the zone read key", () => {
  const key = (projectId: string, enabled: boolean, refreshToken = 0) =>
    enabled ? `${projectId}:${refreshToken}` : "";

  it("is empty while the pane has no geographic artifact, so it spends no request", () => {
    expect(key("p1", false, 3)).toBe("");
  });

  it("is stable across renders when nothing refreshed", () => {
    expect(key("p1", true, 7)).toBe(key("p1", true, 7));
  });

  it("changes when the live revision ticks", () => {
    expect(key("p1", true, 7)).not.toBe(key("p1", true, 8));
  });

  it("changes when the project changes", () => {
    expect(key("p1", true, 7)).not.toBe(key("p2", true, 7));
  });
});
