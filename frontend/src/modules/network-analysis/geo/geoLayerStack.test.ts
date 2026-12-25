import { ScatterplotLayer } from "@deck.gl/layers";
import { describe, expect, it } from "vitest";

import {
  DRAWN_ZONE_OUTLINES_LAYER_ID,
  DRAWN_ZONES_LAYER_ID,
  VERTEX_HANDLE_LAYER_ID,
} from "./drawing/layers";
import { buildGeoLayerStack } from "./geoLayerStack";

function layer(id: string) {
  return new ScatterplotLayer({ id, data: [] });
}

describe("buildGeoLayerStack", () => {
  it("keeps the region wash below entities and drawing controls above them", () => {
    const matrix = [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 4, 1];
    const layers = buildGeoLayerStack({
      graticuleLayer: null,
      imageryLayer: null,
      siteModelLayers: [],
      tiles3dLayer: null,
      extrudedZoneLayer: layer("extruded-zones"),
      arcLayers: null,
      clusterLayers: null,
      alertLayers: null,
      trailLayers: [layer("trail")],
      courseOfActionLayers: [],
      showCourseOfActions: false,
      drawingLayers: [
        layer(DRAWN_ZONES_LAYER_ID),
        layer(DRAWN_ZONE_OUTLINES_LAYER_ID),
        layer(VERTEX_HANDLE_LAYER_ID),
      ],
      nodeLayers: [layer("nodes")],
      iconLayers: [layer("icons")],
      actionRingLayers: [layer("action-rings")],
      labelLayers: [layer("labels")],
      spiderfyLayers: [layer("spiderfy")],
      movingMarkLayers: [layer("moving-marks")],
      annotationLayers: [],
      groundModelMatrix: matrix,
    });

    // Raised shapes are solids: under every mark, so a dot on a roof stays
    // visible and clickable.
    expect(layers.map((candidate) => candidate.id)).toEqual([
      "extruded-zones",
      "trail",
      DRAWN_ZONES_LAYER_ID,
      "nodes",
      "icons",
      "action-rings",
      "labels",
      "moving-marks",
      "spiderfy",
      DRAWN_ZONE_OUTLINES_LAYER_ID,
      VERTEX_HANDLE_LAYER_ID,
    ]);
    expect(
      layers.find((candidate) => candidate.id === DRAWN_ZONES_LAYER_ID)?.props
        .modelMatrix,
    ).toEqual(matrix);
  });

  it("keeps plan routes beneath object marks and includes them only when shown", () => {
    const base = {
      graticuleLayer: null,
      imageryLayer: null,
      siteModelLayers: [],
      tiles3dLayer: null,
      extrudedZoneLayer: null,
      arcLayers: null,
      clusterLayers: null,
      alertLayers: null,
      trailLayers: [],
      courseOfActionLayers: [layer("plan")],
      drawingLayers: null,
      nodeLayers: [layer("nodes")],
      iconLayers: [layer("icons")],
      actionRingLayers: [],
      labelLayers: null,
  spiderfyLayers: null,
      movingMarkLayers: [],
      annotationLayers: [],
      groundModelMatrix: [],
    };

    expect(
      buildGeoLayerStack({ ...base, showCourseOfActions: true }).map(
        (candidate) => candidate.id,
      ),
    ).toEqual(["plan", "nodes", "icons"]);
    expect(
      buildGeoLayerStack({ ...base, showCourseOfActions: false }).map(
        (candidate) => candidate.id,
      ),
    ).toEqual(["nodes", "icons"]);
  });
});
