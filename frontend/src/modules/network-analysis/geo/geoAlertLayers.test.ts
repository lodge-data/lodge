/**
 * The halo's shape, its depth stance, and the one thing that may animate.
 *
 * Every assertion here is a property that fails SILENTLY on a real map: a
 * filled ring hides the state colour it exists to sit beside, a missing depth
 * stance guillotines every mark into a dome under pitch, and a pulse on
 * anything below critical trains an operator to stop seeing motion at all.
 * None of those throw, and none of them fail a render test.
 */

import { describe, expect, it } from "vitest";

import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import { GEO_ICON_MAX_RADIUS_PX } from "./geoMarkMode";
import {
  alertPulseOpacity,
  buildGeoAlertRoutes,
  buildAlertRingData,
  buildGeoAlertRings,
  createGeoAlertLayers,
  geoAlertRadiusPx,
  GEO_ALERT_COLORS,
  GEO_ALERT_LAYER_ID,
  GEO_ALERT_LINE_WIDTHS,
  GEO_ALERT_PULSE_LAYER_ID,
  GEO_ALERT_RADIUS_PX,
  GEO_ALERT_ROUTE_LAYER_ID,
  isRouteStructure,
} from "./geoAlertLayers";
import type { GeoAlertOnMap, GeoAlertSeverity } from "./useGeoAlerts";
import type { GeoStructure } from "./geoZonesApi";

function alert(
  severity: GeoAlertSeverity,
  longitude = -86.58,
  latitude = 34.73,
): GeoAlertOnMap {
  return {
    id: `alert-${severity}-${longitude}`,
    rule_id: "rule-1",
    rule_name: "restart when stuck",
    trigger_kind: "state_dwell",
    severity,
    status: "succeeded",
    error: null,
    entity_id: "entity-1",
    entity_type: "facility",
    entity_name: "Huntsville Plant",
    state: "stuck",
    operation_run_id: "run-1",
    run_status: "pending_approval",
    run_error: null,
    created_at: "2026-08-11T00:00:00Z",
    longitude,
    latitude,
  };
}

describe("the ring never covers the facility", () => {
  it("clears the largest plated icon and both outlines", () => {
    const iconOuterEdge = GEO_ICON_MAX_RADIUS_PX + 3 / 2;
    const ringInnerEdge =
      GEO_ALERT_RADIUS_PX - GEO_ALERT_LINE_WIDTHS.critical / 2;
    expect(ringInnerEdge - iconOuterEdge).toBeGreaterThanOrEqual(2);
  });

  it("stays tight to the zoom-scaled icon instead of using its site-scale size", () => {
    expect(geoAlertRadiusPx(8)).toBe(12);
    expect(geoAlertRadiusPx(11)).toBe(21);
  });

  it("is stroked and not filled", () => {
    const layers = createGeoAlertLayers({
      rings: buildGeoAlertRings([alert("warning")]),
      pulsePhase: 0,
    });
    expect(layers).not.toBeNull();
    expect(layers![0].props.stroked).toBe(true);
    expect(layers![0].props.filled).toBe(false);
  });

  it("measures its radius in pixels, never on the ground", () => {
    // A world-sized radius would turn a notification into an area claim about
    // an affected zone that no data supports.
    const layers = createGeoAlertLayers({
      rings: buildGeoAlertRings([alert("warning")]),
      pulsePhase: 0,
    });
    expect(layers![0].props.radiusUnits).toBe("pixels");
    expect(layers![0].props.lineWidthUnits).toBe("pixels");
  });

  it("does not swallow the click meant for the facility under it", () => {
    const layers = createGeoAlertLayers({
      rings: buildGeoAlertRings([alert("critical")]),
      pulsePhase: 0,
    });
    expect(layers!.every((layer) => layer.props.pickable === false)).toBe(true);
  });
});

describe("a place is not a route", () => {
  it("never draws an alert along the polygon its entity owns", () => {
    const facilityAlert = { ...alert("critical"), entity_id: "plant-7" };
    const footprint = {
      entity_id: "plant-7",
      entity_type: "facility",
      label: "Plant 7",
      zone_kind: null,
      geometry_kind: "polygon" as const,
      bounds: [-87.93, 42.87, -87.92, 42.88] as [number, number, number, number],
      geometry: {
        type: "Polygon" as const,
        coordinates: [
          [
            [-87.93, 42.87],
            [-87.92, 42.87],
            [-87.92, 42.88],
            [-87.93, 42.87],
          ],
        ],
      },
    } satisfies GeoStructure;
    expect(isRouteStructure(footprint)).toBe(false);
    expect(buildGeoAlertRoutes([facilityAlert], [footprint])).toEqual({ steady: [], critical: [] });
  });
});

describe("the depth stance the basemap requires", () => {
  it("samples every route vertex onto terrain when a sampler is available", () => {
    const routeAlert = {
      ...alert("critical"),
      entity_id: "route-12",
      entity_type: "route",
      rule_name: "Route 12 needs action",
    };
    const routes = buildGeoAlertRoutes(
      [routeAlert],
      [
        {
          entity_id: "route-12",
          entity_type: "route",
          label: "Route 12",
          zone_kind: null,
          geometry_kind: "line",
          bounds: [-87.93, 42.87, -87.92, 42.88],
          geometry: {
            type: "LineString",
            coordinates: [
              [-87.93, 42.87],
              [-87.92, 42.88],
            ],
          },
        },
      ],
      ([longitude]) => (longitude === -87.93 ? 211 : 214),
    );
    expect(routes.critical[0].path).toEqual([
      [-87.93, 42.87, 211],
      [-87.92, 42.88, 214],
    ]);
  });

  it("carries the pane's overlay parameters on every ring layer", () => {
    // Without these the ground's depth write clips a billboarded ring into a
    // dome under pitch -- the bug already reported once as "domes".
    const layers = createGeoAlertLayers({
      rings: buildGeoAlertRings([alert("warning"), alert("critical", -86.5)]),
      pulsePhase: 0,
    });
    expect(layers).toHaveLength(2);
    for (const layer of layers!) {
      expect(layer.props.parameters).toBe(GEO_OVERLAY_PARAMETERS);
      expect(layer.props.billboard).toBe(true);
    }
  });

  it("lifts route alerts onto the same ground plane as observed tracks", () => {
    const groundMatrix = [
      1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 1729, 1,
    ] as const;
    const layers = createGeoAlertLayers({
      rings: { steady: null, critical: null },
      routes: {
        steady: [
          {
            id: "route-alert",
            path: [
              [-87.93, 42.87],
              [-87.92, 42.88],
            ],
            color: GEO_ALERT_COLORS.warning,
            lineWidth: 5,
          },
        ],
        critical: [],
      },
      pulsePhase: 0,
      modelMatrix: [1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1, 0, 0, 0, 0, 1],
      routeModelMatrix: groundMatrix,
    });
    expect(layers).toHaveLength(1);
    expect(layers![0].id).toBe(GEO_ALERT_ROUTE_LAYER_ID);
    expect(layers![0].props.modelMatrix).toBe(groundMatrix);
  });
});

describe("only critical pulses", () => {
  it("puts the critical alerts in their own layer", () => {
    const rings = buildGeoAlertRings([
      alert("info", -87),
      alert("warning", -86.9),
      alert("critical", -86.8),
    ]);
    const layers = createGeoAlertLayers({ rings, pulsePhase: 0 });
    const ids = layers!.map((layer) => layer.id);
    expect(ids).toEqual([GEO_ALERT_LAYER_ID, GEO_ALERT_PULSE_LAYER_ID]);
    // Two below critical in the steady buffer, one above it in the pulse one.
    expect(rings.steady!.length).toBe(2);
    expect(rings.critical!.length).toBe(1);
  });

  it("leaves the steady layer at full opacity whatever the phase", () => {
    const rings = buildGeoAlertRings([
      alert("warning"),
      alert("critical", -86.5),
    ]);
    for (const phase of [0, 0.25, 0.5, 0.75]) {
      const layers = createGeoAlertLayers({ rings, pulsePhase: phase });
      expect(layers![0].props.opacity).toBe(1);
    }
  });

  it("breathes the critical layer without ever letting it vanish", () => {
    const rings = buildGeoAlertRings([alert("critical")]);
    const opacities = [0, 0.25, 0.5, 0.75].map(
      (phase) =>
        createGeoAlertLayers({ rings, pulsePhase: phase })![0].props
          .opacity as number,
    );
    // It moves...
    expect(new Set(opacities).size).toBeGreaterThan(1);
    // ...and it never reaches a trough an operator could scan past.
    for (const opacity of opacities)
      expect(opacity).toBeGreaterThanOrEqual(0.5);
    expect(Math.max(...opacities)).toBeLessThanOrEqual(1);
  });

  it("holds the same data reference across phases so nothing re-uploads", () => {
    // The whole reason the severities are split into two buffer sets: deck.gl
    // compares ``data`` by reference, so an animating map that rebuilt it
    // would re-upload every attribute sixty times a second.
    const rings = buildGeoAlertRings([alert("critical")]);
    const first = createGeoAlertLayers({ rings, pulsePhase: 0 })![0];
    const second = createGeoAlertLayers({ rings, pulsePhase: 0.5 })![0];
    expect(second.props.data).toBe(first.props.data);
  });

  it("has no pulse layer at all when nothing is critical", () => {
    const layers = createGeoAlertLayers({
      rings: buildGeoAlertRings([alert("info"), alert("warning", -86.5)]),
      pulsePhase: 0,
    });
    expect(layers!.map((layer) => layer.id)).toEqual([GEO_ALERT_LAYER_ID]);
  });
});

describe("the buffers", () => {
  it("carries positions at float64 so a ring lands on the right building", () => {
    // A Float32Array would quantize longitude to roughly a metre near the
    // meridian, which is enough to ring the facility next door.
    const data = buildAlertRingData([alert("warning", -86.58, 34.73)], () => 0);
    expect(data.attributes.getPosition.value).toBeInstanceOf(Float64Array);
    expect(data.attributes.getPosition.value[0]).toBe(-86.58);
    expect(data.attributes.getPosition.value[1]).toBe(34.73);
    expect(data.attributes.getRadius.value[0]).toBe(GEO_ALERT_RADIUS_PX);
  });

  it("writes the caller's zoom-matched radius into every ring", () => {
    const radius = geoAlertRadiusPx(8);
    const data = buildAlertRingData([alert("warning")], () => 0, radius);
    expect(data.attributes.getRadius.value[0]).toBe(radius);
  });

  it("encodes severity in stroke width as well as in colour", () => {
    // Colour alone is not a severity a reader with a colour-vision deficiency
    // can distinguish.
    const data = buildAlertRingData(
      [alert("info", -87), alert("warning", -86.9), alert("critical", -86.8)],
      () => 0,
    );
    expect([...data.attributes.getLineWidth.value]).toEqual([
      GEO_ALERT_LINE_WIDTHS.info,
      GEO_ALERT_LINE_WIDTHS.warning,
      GEO_ALERT_LINE_WIDTHS.critical,
    ]);
    expect([...data.attributes.getLineColor.value.slice(8, 12)]).toEqual(
      GEO_ALERT_COLORS.critical,
    );
  });

  it("returns null buffers rather than empty ones", () => {
    const rings = buildGeoAlertRings([]);
    expect(rings.steady).toBeNull();
    expect(rings.critical).toBeNull();
    expect(createGeoAlertLayers({ rings, pulsePhase: 0 })).toBeNull();
  });
});

describe("the pulse curve", () => {
  it("returns to where it started, so there is no jump per cycle", () => {
    expect(alertPulseOpacity(0)).toBeCloseTo(alertPulseOpacity(1));
  });

  it("peaks in the middle of the breath", () => {
    expect(alertPulseOpacity(0.5)).toBeGreaterThan(alertPulseOpacity(0));
    expect(alertPulseOpacity(0.5)).toBe(1);
  });
});

describe("the ring's altitude follows the marks", () => {
  it("writes whatever the caller's convention says, not a hardcoded zero", () => {
    // The ring shares the marks' modelMatrix, so it must share their idea of
    // what a z means. It wrote 0 unconditionally, which is right only while the
    // pane draws flat: once every mark has an elevation the matrix becomes
    // MINUS the scene plane and a 0 puts the ring a full plane underground --
    // 1,730 m at Golden. Same defect as the icons, one layer over.
    const data = buildAlertRingData([alert("critical")], () => 1729.7);
    expect(data.attributes.getPosition.value[2]).toBeCloseTo(1729.7);
  });
});
