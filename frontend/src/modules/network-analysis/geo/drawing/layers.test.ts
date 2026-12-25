import { describe, expect, it } from "vitest";

import { GEO_OVERLAY_PARAMETERS } from "../geoDepth";
import {
  buildDrawingLayers,
  DRAWN_ZONE_OUTLINES_LAYER_ID,
  DRAWN_ZONES_LAYER_ID,
} from "./layers";
import { drawnZoneFromPick } from "./useGeoDrawing";

const ZONE = {
  id: "zone-1",
  name: "Review area",
  use_as_filter: false,
  geometry: {
    type: "Polygon" as const,
    coordinates: [[[-105, 39], [-104, 39], [-104, 40], [-105, 39]]] as [number, number][][],
  },
};

describe("buildDrawingLayers", () => {
  it("keeps analyst regions above terrain in the shared depth buffer", () => {
    const layers = buildDrawingLayers({
      zones: [
        {
          id: "zone-1",
          name: "Review area",
          use_as_filter: false,
          geometry: {
            type: "Polygon",
            coordinates: [[[-105, 39], [-104, 39], [-104, 40], [-105, 39]]],
          },
        },
      ],
      draft: [],
      cursor: null,
      editingZoneId: null,
      selectedVertex: null,
      draftInvalid: false,
    });
    expect(layers.every((layer) => layer.props.parameters === GEO_OVERLAY_PARAMETERS)).toBe(true);
  });

  it("keeps entities inside a region clickable through its fill", () => {
    const layers = buildDrawingLayers({
      zones: [{ id: "zone-1", name: "Review area", use_as_filter: false, geometry: { type: "Polygon", coordinates: [[[-105, 39], [-104, 39], [-104, 40], [-105, 39]]] } }],
      draft: [],
      cursor: null,
      editingZoneId: null,
      selectedVertex: null,
      draftInvalid: false,
    });
    expect(layers.find((layer) => layer.id === DRAWN_ZONES_LAYER_ID)?.props.pickable).toBe(false);
    expect(layers.find((layer) => layer.id === DRAWN_ZONE_OUTLINES_LAYER_ID)?.props.pickable).toBe(true);
  });

  it("renders a selected region color in both its fill and outline", () => {
    const zone = { ...ZONE, tone: "blue" as const };
    const layers = buildDrawingLayers({
      zones: [zone],
      draft: [],
      cursor: null,
      editingZoneId: null,
      selectedVertex: null,
      draftInvalid: false,
    });
    const fillProps = layers.find((layer) => layer.id === DRAWN_ZONES_LAYER_ID)?.props as unknown as {
      getFillColor: (value: typeof zone) => number[];
    };
    const outlineProps = layers.find((layer) => layer.id === DRAWN_ZONE_OUTLINES_LAYER_ID)?.props as unknown as {
      getColor: (value: typeof zone) => number[];
    };
    expect(fillProps.getFillColor(zone)).toEqual([56, 189, 248, 60]);
    expect(outlineProps.getColor(zone)).toEqual([56, 189, 248, 200]);
  });

  it("routes clicks on the visible outline and label to the region editor", () => {
    expect(drawnZoneFromPick({ object: ZONE, layer: { id: DRAWN_ZONE_OUTLINES_LAYER_ID } }))
      .toBe(ZONE);
    expect(drawnZoneFromPick({ object: ZONE, layer: { id: `${DRAWN_ZONES_LAYER_ID}-labels` } }))
      .toBe(ZONE);
    expect(drawnZoneFromPick({ object: ZONE, layer: { id: DRAWN_ZONES_LAYER_ID } }))
      .toBeNull();
  });
});
