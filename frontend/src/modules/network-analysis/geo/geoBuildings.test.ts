/**
 * The 3D buildings layer, and the two facts about a published style it must
 * never assume.
 *
 * Both failures here are silent. Binding the extrusion to a source id that does
 * not exist draws a map with no buildings and a console error nobody reads;
 * appending it after the style's symbol layers hides every place name in the
 * city centre, which is exactly where an analyst is reading them.
 */

import { describe, expect, it } from "vitest";

import {
  buildingSourceRef,
  buildingsInsertIndex,
  geoBuildingsLayer,
  styleExtrudesAlready,
  withGeoBuildings,
  BUILDINGS_MIN_ZOOM,
  BUILDING_SOURCE_LAYER,
  GEO_BUILDINGS_LAYER_ID,
} from "./geoBuildings";
import type { GeoStyleDocument } from "./geoMapStyle";

function styleWithLayers(
  layers: GeoStyleDocument["layers"],
): GeoStyleDocument {
  return { version: 8, sources: {}, layers };
}

const LIBERTY_LIKE = styleWithLayers([
  { id: "background", type: "background" },
  { id: "water", type: "fill", source: "openmaptiles", "source-layer": "water" },
  {
    id: "building",
    type: "fill",
    source: "openmaptiles",
    "source-layer": BUILDING_SOURCE_LAYER,
  },
  {
    id: "place-city",
    type: "symbol",
    source: "openmaptiles",
    "source-layer": "place",
  },
]);

describe("buildingSourceRef", () => {
  it("reads the source id off the style rather than assuming one", () => {
    // A published style names its vector source whatever it likes. Hardcoding
    // "openmaptiles" would bind the extrusion to nothing the day a deployment
    // configures a style that calls it something else.
    expect(buildingSourceRef(LIBERTY_LIKE)).toEqual({
      source: "openmaptiles",
      sourceLayer: BUILDING_SOURCE_LAYER,
    });
  });

  it("finds the source under a name this repo has never seen", () => {
    const style = styleWithLayers([
      {
        id: "b",
        type: "fill",
        source: "vector-tiles-v3",
        "source-layer": BUILDING_SOURCE_LAYER,
      },
    ]);
    expect(buildingSourceRef(style)?.source).toBe("vector-tiles-v3");
  });

  it("answers null for a style with no buildings at all", () => {
    // A minimal or satellite style is a legitimate deployment, not an error.
    expect(buildingSourceRef(styleWithLayers([]))).toBeNull();
  });
});

describe("buildingsInsertIndex", () => {
  it("puts the buildings under the first symbol layer", () => {
    // Place names and road shields have to draw over the towers. Appended
    // instead, a downtown covers every label in the city centre.
    expect(buildingsInsertIndex(LIBERTY_LIKE.layers)).toBe(3);
  });

  it("appends when a style has no symbol layers to stay under", () => {
    expect(buildingsInsertIndex([{ id: "bg", type: "background" }])).toBe(1);
  });
});

describe("geoBuildingsLayer", () => {
  const layer = geoBuildingsLayer(
    { source: "openmaptiles", sourceLayer: BUILDING_SOURCE_LAYER },
    "dark",
  );
  const paint = layer.paint as Record<string, unknown>;

  it("extrudes to the tagged height and starts at the tagged base", () => {
    // ``render_min_height`` is what keeps a building on a podium or a slope
    // from starting underground, which reads as a tower sunk into the hill.
    expect(paint["fill-extrusion-height"]).toEqual([
      "coalesce",
      ["get", "render_height"],
      0,
    ]);
    expect(paint["fill-extrusion-base"]).toEqual([
      "coalesce",
      ["get", "render_min_height"],
      0,
    ]);
  });

  it("draws a footprint with no height flat rather than inventing one", () => {
    // OSM height coverage is thin outside dense downtowns. A default storey
    // count would put invented towers across a suburb and an analyst would
    // read them as real.
    expect(paint["fill-extrusion-height"]).toContainEqual([
      "get",
      "render_height",
    ]);
  });

  it("stays fully opaque", () => {
    // Below 1 MapLibre renders extrusions in a translucent pass where the far
    // wall of a building draws over its near wall. It looks like a rendering
    // bug because it is one.
    expect(paint["fill-extrusion-opacity"]).toBe(1);
  });

  it("skips the footprints the schema marks as not extrudable", () => {
    // ``hide_3d`` marks building PARTS and roof outlines. Extruding them puts
    // a second box inside the first.
    expect(layer.filter).toEqual(["!=", ["get", "hide_3d"], true]);
  });

  it("does not ask for buildings below the zoom the schema carries them", () => {
    expect(layer.minzoom).toBe(BUILDINGS_MIN_ZOOM);
  });
});

describe("withGeoBuildings", () => {
  it("inserts one extrusion layer under the labels", () => {
    const next = withGeoBuildings(LIBERTY_LIKE, "dark");
    expect(next.layers.map((layer) => layer.id)).toEqual([
      "background",
      "water",
      "building",
      GEO_BUILDINGS_LAYER_ID,
      "place-city",
    ]);
  });

  it("leaves a style with no building source exactly as it was", () => {
    const style = styleWithLayers([{ id: "bg", type: "background" }]);
    expect(withGeoBuildings(style, "dark")).toBe(style);
  });

  it("does not mutate the document it was given", () => {
    const before = LIBERTY_LIKE.layers.length;
    withGeoBuildings(LIBERTY_LIKE, "light");
    expect(LIBERTY_LIKE.layers).toHaveLength(before);
  });
});

describe("styleExtrudesAlready", () => {
  it("defers to a style that extrudes, whatever the layer is called", () => {
    // Liberty's is ``building-3d``, but the name is not what makes a second
    // extrusion wrong -- the double-draw is. Two extrusions over one footprint
    // means two colours, two heights and the depth buffer fighting along every
    // wall, so the test is on the TYPE.
    const liberty = styleWithLayers([
      { id: "building", type: "fill", source: "omt", "source-layer": "building" },
      {
        id: "somebody-elses-name",
        type: "fill-extrusion",
        source: "omt",
        "source-layer": "building",
      },
    ]);
    expect(styleExtrudesAlready(liberty)).toBe(true);
    expect(withGeoBuildings(liberty, "light")).toBe(liberty);
  });

  it("extrudes for a style that ships none, so the city is not flat", () => {
    // Positron: 55 layers, no extrusion anywhere. Deferring to it would mean a
    // deployment on the light theme simply has no buildings, which is a missing
    // feature rather than the style exercising restraint.
    const positron = styleWithLayers([
      { id: "background", type: "background" },
      { id: "building", type: "fill", source: "omt", "source-layer": "building" },
      { id: "place-city", type: "symbol", source: "omt" },
    ]);
    expect(styleExtrudesAlready(positron)).toBe(false);
    const next = withGeoBuildings(positron, "light");
    expect(next.layers.map((layer) => layer.id)).toContain(
      GEO_BUILDINGS_LAYER_ID,
    );
  });
});
