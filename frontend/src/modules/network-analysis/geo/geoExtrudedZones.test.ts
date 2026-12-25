/**
 * Raised shapes: which ones rise, where they stand, what colour they wear, and
 * that clicking one selects its entity the way clicking its mark does.
 */

import { describe, expect, it, vi } from "vitest";

import { NO_VALUE_COLOR, rampColorAt } from "@lodge-labs/gpu-graph";
import { paletteColorAt } from "../nodeColorSource";

import {
  GEO_EXTRUDED_ZONE_LAYER_ID,
  createExtrudedZoneLayer,
  extrudedZoneData,
  footprintGround,
  isExtrudedStructure,
  solidEdge,
  solidFill,
  zoneColorByEntity,
} from "./geoExtrudedZones";
import { geoContextEntityId } from "./geoContextTarget";
import { GEO_SOLID_PARAMETERS } from "./geoDepth";
import type { GeoStructure } from "./geoZonesApi";

const RING = [
  [-77.5, 37.1],
  [-77.49, 37.1],
  [-77.49, 37.11],
  [-77.5, 37.11],
  [-77.5, 37.1],
];

function shape(overrides: Partial<GeoStructure> = {}): GeoStructure {
  return {
    entity_id: "hall-a",
    entity_type: "building",
    label: "Hall A",
    geometry_kind: "polygon",
    geometry: { type: "Polygon", coordinates: [RING] },
    bounds: [-77.5, 37.1, -77.49, 37.11],
    extrusion: { height_m: 30, base_m: 0 },
    ...overrides,
  };
}

const opaque = (color: readonly number[]) => [color[0], color[1], color[2], 255];

describe("isExtrudedStructure", () => {
  it("raises exactly the shapes the server gave a height", () => {
    expect(isExtrudedStructure(shape())).toBe(true);
    expect(isExtrudedStructure(shape({ extrusion: null }))).toBe(false);
    expect(isExtrudedStructure(shape({ extrusion: undefined }))).toBe(false);
  });
});

describe("zoneColorByEntity", () => {
  it("gives categories palette slots in sorted order, independent of row order", () => {
    const rows = [
      shape({ entity_id: "b", color: { property: "status", scale: "categorical", value: "planned" } }),
      shape({ entity_id: "a", color: { property: "status", scale: "categorical", value: "live" } }),
      shape({ entity_id: "c", color: { property: "status", scale: "categorical", value: null } }),
    ];
    const forward = zoneColorByEntity(rows);
    const reversed = zoneColorByEntity([...rows].reverse());
    expect(forward.get("a")).toEqual(opaque(paletteColorAt(0)));
    expect(forward.get("b")).toEqual(opaque(paletteColorAt(1)));
    expect(forward.get("c")).toEqual(opaque(NO_VALUE_COLOR));
    expect(reversed).toEqual(forward);
  });

  it("places numbers on the ramp across their own type's range", () => {
    const colors = zoneColorByEntity([
      shape({ entity_id: "low", color: { property: "mw", scale: "numeric", value: 10 } }),
      shape({ entity_id: "high", color: { property: "mw", scale: "numeric", value: 90 } }),
      shape({ entity_id: "none", color: { property: "mw", scale: "numeric", value: null } }),
    ]);
    expect(colors.get("low")).toEqual(opaque(rampColorAt(0)));
    expect(colors.get("high")).toEqual(opaque(rampColorAt(1)));
    expect(colors.get("none")).toEqual(opaque(NO_VALUE_COLOR));
  });

  it("keeps two types colouring by the same property as two legends", () => {
    const colors = zoneColorByEntity([
      shape({ entity_id: "hall", color: { property: "status", scale: "categorical", value: "z" } }),
      shape({
        entity_id: "yard",
        entity_type: "yard",
        color: { property: "status", scale: "categorical", value: "z" },
      }),
    ]);
    expect(colors.get("hall")).toEqual(opaque(paletteColorAt(0)));
    expect(colors.get("yard")).toEqual(opaque(paletteColorAt(0)));
    expect(zoneColorByEntity([shape()]).size).toBe(0);
  });
});

describe("footprintGround", () => {
  it("seats a footprint on its lowest sampled corner", () => {
    const ground = (location: [number, number]) => (location[0] === -77.49 ? 95 : 100);
    expect(footprintGround([[RING]], ground)).toBe(95);
  });

  it("is unknown until the mesh answers", () => {
    expect(footprintGround([[RING]], () => null)).toBeNull();
  });

  it("bounds the samples on a very detailed outline", () => {
    const ring = Array.from({ length: 10_000 }, (_, index) => [index / 1e6, 0]);
    const groundAt = vi.fn(() => 1);
    footprintGround([[ring]], groundAt);
    expect(groundAt.mock.calls.length).toBeLessThanOrEqual(64);
  });
});

describe("extrudedZoneData", () => {
  it("puts every vertex at ground plus base and extrudes the remainder", () => {
    const [datum] = extrudedZoneData({
      structures: [shape({ extrusion: { height_m: 30, base_m: 4 } })],
      groundAt: () => 120,
      fallbackGround: 0,
    });
    expect(datum?.entityId).toBe("hall-a");
    expect(datum?.elevation).toBe(26);
    expect(datum?.polygon[0]?.every((vertex) => vertex[2] === 124)).toBe(true);
  });

  it("falls back to the scene plane until the mesh answers", () => {
    const [datum] = extrudedZoneData({
      structures: [shape()],
      groundAt: () => null,
      fallbackGround: 250,
    });
    expect(datum?.polygon[0]?.[0]?.[2]).toBe(250);
  });

  it("emits one datum per part of a multipolygon and skips flat shapes", () => {
    const data = extrudedZoneData({
      structures: [
        shape({ geometry: { type: "MultiPolygon", coordinates: [[RING], [RING]] } }),
        shape({ entity_id: "flat", extrusion: null }),
      ],
      groundAt: () => 0,
      fallbackGround: 0,
    });
    expect(data.map((datum) => datum.entityId)).toEqual(["hall-a", "hall-a"]);
  });
});

describe("createExtrudedZoneLayer", () => {
  const data = extrudedZoneData({
    structures: [shape()],
    groundAt: () => 0,
    fallbackGround: 0,
  });
  const colorFor = () => null;

  it("is a pickable extruded solid that selects its entity on click", () => {
    const onSelect = vi.fn();
    const layer = createExtrudedZoneLayer({ data, colorFor, onSelect });
    expect(layer?.id).toBe(GEO_EXTRUDED_ZONE_LAYER_ID);
    const props = layer?.props as unknown as Record<string, unknown>;
    expect(props.extruded).toBe(true);
    expect(props.pickable).toBe(true);
    expect(props.parameters).toEqual(GEO_SOLID_PARAMETERS);
    // Colour is read per datum and keyed on the resolver, so a recolour
    // re-uploads colours without re-seating geometry.
    expect(props.updateTriggers).toEqual({ getFillColor: colorFor, getLineColor: colorFor });
    const onClick = props.onClick as (info: unknown) => boolean;
    expect(onClick({ object: data[0] })).toBe(true);
    expect(onSelect).toHaveBeenCalledWith("hall-a");
    expect(onClick({ object: null })).toBe(false);
  });

  it("resolves through the pane's shared pick path, so hover cards and menus work", () => {
    const layer = createExtrudedZoneLayer({ data, colorFor });
    expect(
      geoContextEntityId({ layer, object: data[0] } as never, null),
    ).toBe("hall-a");
  });

  it("draws nothing for no shapes and takes no clicks when selection is off", () => {
    expect(createExtrudedZoneLayer({ data: [], colorFor })).toBeNull();
    const props = createExtrudedZoneLayer({ data, colorFor })?.props as unknown as Record<string, unknown>;
    expect(props.onClick).toBeUndefined();
  });
});

describe("solid colours", () => {
  it("wears its colour at the solid alpha, the slate when it has none, and a darker edge", () => {
    expect(solidFill([200, 100, 50, 255]).slice(0, 3)).toEqual([200, 100, 50]);
    expect(solidFill(null).slice(0, 3)).toEqual(NO_VALUE_COLOR.slice(0, 3));
    // Alpha 0 is a hidden mark: no colour to borrow.
    expect(solidFill([200, 100, 50, 0]).slice(0, 3)).toEqual(NO_VALUE_COLOR.slice(0, 3));
    expect(solidEdge([200, 100, 50, 255])).toEqual([110, 55, 28, 255]);
  });
});

describe("footprintGround across parts", () => {
  it("strides across several rings as one list and still finds the lowest", () => {
    const ring = Array.from({ length: 50 }, (_, index) => [index, 0]);
    const low = Array.from({ length: 50 }, (_, index) => [100 + index, 0]);
    const groundAt = vi.fn((location: [number, number]) => (location[0] >= 100 ? 5 : 9));
    expect(footprintGround([[ring], [low]], groundAt)).toBe(5);
    expect(groundAt.mock.calls.length).toBeLessThanOrEqual(64);
  });
});
