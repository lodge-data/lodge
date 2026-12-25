/**
 * The alert halo: a ring around a facility that is asking for attention.
 *
 * A RING, NOT A PIN. An ``IconLayer`` marker was the obvious shape and is the
 * wrong one twice over: it needs a texture atlas the pane does not otherwise
 * load, and -- decisively -- a pin sits ON the facility and hides it. The
 * dot's colour is the object's operational STATE, which is the thing an
 * operator is reading the map for; a mark that covers it trades the reading
 * for the notification. A ring is drawn around the dot, so both facts survive.
 *
 * Hence ``stroked: true, filled: false`` and a pixel radius. Filled would put
 * the occlusion straight back at lower opacity, and a world-sized radius would
 * make the halo an area claim about a blast radius the data never made.
 *
 * BENEATH THE NODE LAYER in the stack, for the same reason: the state colour
 * is never occluded, even where two facilities' halos overlap.
 *
 * ONLY CRITICAL PULSES, and the pulse stops when the tab is hidden. A map
 * where something is always moving teaches an operator to stop seeing motion,
 * at which point the animation has spent the pane's whole attention budget to
 * convey nothing. Motion is reserved for the one level that means "the
 * automation could not act and nobody else knows", and an animation running in
 * a background tab is a wakelock on somebody's laptop for pixels nobody is
 * looking at.
 */

import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { PathLayer, ScatterplotLayer } from "@deck.gl/layers";

import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";
import { geoIconRadiusPx, GEO_ICON_MAX_RADIUS_PX } from "./geoMarkMode";
import type { GeoAlertOnMap, GeoAlertSeverity } from "./useGeoAlerts";
import type { GeoStructure } from "./geoZonesApi";

export const GEO_ALERT_LAYER_ID = "network-geo-alerts";
export const GEO_ALERT_PULSE_LAYER_ID = "network-geo-alerts-pulse";
export const GEO_ALERT_ROUTE_LAYER_ID = "network-geo-alerts-route";
export const GEO_ALERT_ROUTE_PULSE_LAYER_ID = "network-geo-alerts-route-pulse";

/**
 * Ring ink per severity.
 *
 * Red means alert at every severity. Severity remains encoded by stroke width
 * and the critical pulse; reusing orange here would collide with the separate
 * live-action ring and make an available operation look like an incident.
 */
export const GEO_ALERT_COLORS: Record<
  GeoAlertSeverity,
  [number, number, number, number]
> = {
  info: [239, 68, 68, 255],
  warning: [239, 68, 68, 255],
  critical: [239, 68, 68, 255],
};

/** Stroke width per severity. The one channel that survives at any zoom and
 *  in a four-up cell, and it is redundant with colour on purpose -- colour
 *  alone is not a severity an operator with a colour-vision deficiency can
 *  read. */
export const GEO_ALERT_LINE_WIDTHS: Record<GeoAlertSeverity, number> = {
  info: 1.5,
  warning: 2,
  critical: 3,
};

/** Ring radius in pixels, outside the largest plated marker the pane draws.
 *
 * The largest icon has a 16 px radius and a 3 px outline. A critical alert's
 * own 3 px stroke extends inward from its radius too, so 21 px leaves a visible
 * 2 px gap between those outer edges. Constant rather than derived per entity:
 * alert prominence must not shrink with an unrelated size metric. */
export const GEO_ALERT_RADIUS_PX = GEO_ICON_MAX_RADIUS_PX + 5;

/** Zoom-matched halo radius. The five-pixel allowance covers the marker and
 * ring outlines while preserving a two-pixel gap at every icon size. */
export function geoAlertRadiusPx(zoom: number): number {
  return geoIconRadiusPx(zoom) + 5;
}

/** How far the critical ring breathes, as an opacity range. Deliberately
 *  narrow: the ring must never become invisible at the trough, because a mark
 *  that disappears periodically is one an operator can scan straight past. */
const PULSE_MIN_OPACITY = 0.55;
const PULSE_MAX_OPACITY = 1;

/** One full breath, in milliseconds. Slow enough to read as breathing rather
 *  than blinking; a blink is an error state in every other instrument. */
export const GEO_ALERT_PULSE_PERIOD_MS = 2200;

/**
 * Opacity for a phase in [0, 1). A cosine, so the turn at each end is smooth
 * and there is no instant at which the ring jumps.
 */
export function alertPulseOpacity(phase: number): number {
  const eased = (1 - Math.cos(phase * 2 * Math.PI)) / 2;
  return PULSE_MIN_OPACITY + eased * (PULSE_MAX_OPACITY - PULSE_MIN_OPACITY);
}

interface AlertRingData {
  length: number;
  attributes: {
    getPosition: { value: Float64Array; size: number };
    getRadius: { value: Float32Array; size: number };
    getLineColor: { value: Uint8ClampedArray; size: number };
    getLineWidth: { value: Float32Array; size: number };
  };
}

interface AlertRouteFeature {
  id: string;
  path: Array<[number, number] | [number, number, number]>;
  color: [number, number, number, number];
  lineWidth: number;
}

export interface GeoAlertRouteBuffers {
  steady: AlertRouteFeature[];
  critical: AlertRouteFeature[];
}

/** Whether a structure is a corridor an alert can be drawn along. The zone
 *  list carries every shape the map paints, and a facility's own polygon
 *  sharing the alert's entity id is a place, not a route: an alert matched
 *  to it would draw neither ring nor line. Only a line qualifies. */
export function isRouteStructure(structure: GeoStructure): boolean {
  return structure.geometry_kind === "line";
}

function routeAlertStructure(
  alert: GeoAlertOnMap,
  structures: readonly GeoStructure[],
): GeoStructure | null {
  const rule = alert.rule_name.toLowerCase();
  return (
    structures.find(
      (structure) => isRouteStructure(structure) && structure.entity_id === alert.entity_id,
    ) ??
    structures.find(
      (structure) =>
        isRouteStructure(structure) &&
        structure.entity_type === "route" &&
        rule.includes(structure.label.toLowerCase()),
    ) ??
    null
  );
}

/** Route alerts are a corridor condition, not a facility condition. Match the
 *  alert to the supplied road geometry and color that line; never put a ring
 *  at one arbitrary route coordinate. */
export function buildGeoAlertRoutes(
  alerts: readonly GeoAlertOnMap[],
  structures: readonly GeoStructure[] = [],
  elevationAt?: (position: [number, number]) => number,
): GeoAlertRouteBuffers {
  const byRoute = new Map<
    string,
    { structure: GeoStructure; severity: GeoAlertSeverity }
  >();
  for (const alert of alerts) {
    const structure = routeAlertStructure(alert, structures);
    if (!structure || structure.geometry.type !== "LineString") continue;
    const current = byRoute.get(structure.entity_id);
    const severity =
      current?.severity === "critical" || alert.severity === "critical"
        ? "critical"
        : current?.severity === "warning" || alert.severity === "warning"
          ? "warning"
          : "info";
    byRoute.set(structure.entity_id, { structure, severity });
  }
  const steady: AlertRouteFeature[] = [];
  const critical: AlertRouteFeature[] = [];
  for (const [entityId, { structure, severity }] of byRoute) {
    const feature = {
      id: `${GEO_ALERT_ROUTE_LAYER_ID}-${entityId}`,
      path: (structure.geometry.coordinates as [number, number][]).map(
        (position) =>
          elevationAt
            ? ([...position, elevationAt(position)] as [number, number, number])
            : position,
      ),
      color: GEO_ALERT_COLORS[severity],
      lineWidth: Math.max(5, GEO_ALERT_LINE_WIDTHS[severity] + 2),
    } satisfies AlertRouteFeature;
    (severity === "critical" ? critical : steady).push(feature);
  }
  return { steady, critical };
}

/**
 * Binary attributes for a set of alerts.
 *
 * ``Float64Array`` on ``getPosition`` for the same reason the node layer uses
 * one: deck.gl splits a float64 position into its fp64 low half itself, and a
 * ``Float32Array`` would quantize longitudes to roughly a metre near the
 * meridian -- enough to ring the building next door.
 */
export function buildAlertRingData(
  alerts: readonly GeoAlertOnMap[],
  /**
   * The altitude to write for an alert's entity, in the SAME convention the
   * mark buffers use -- absolute ground metres while the pane applies
   * elevation, 0 while it draws flat.
   *
   * It has to be passed rather than assumed, because the ring shares the
   * marks' modelMatrix and the two halves are one correction. A ring that
   * always wrote 0 was correct only while the pane drew flat: the moment every
   * mark has an elevation the matrix flips to MINUS the scene plane, and a 0
   * becomes a full plane underground -- 1,730 m at Golden -- which is the icon
   * bug this pane already paid for once, in a second layer.
   */
  elevationFor: (alert: GeoAlertOnMap) => number,
  radiusPx: number = GEO_ALERT_RADIUS_PX,
): AlertRingData {
  const positions = new Float64Array(alerts.length * 3);
  const radii = new Float32Array(alerts.length);
  const lineColors = new Uint8ClampedArray(alerts.length * 4);
  const lineWidths = new Float32Array(alerts.length);
  alerts.forEach((alert, index) => {
    positions[index * 3] = alert.longitude;
    positions[index * 3 + 1] = alert.latitude;
    positions[index * 3 + 2] = elevationFor(alert);
    radii[index] = radiusPx;
    const color = GEO_ALERT_COLORS[alert.severity] ?? GEO_ALERT_COLORS.warning;
    lineColors[index * 4] = color[0];
    lineColors[index * 4 + 1] = color[1];
    lineColors[index * 4 + 2] = color[2];
    lineColors[index * 4 + 3] = color[3];
    lineWidths[index] =
      GEO_ALERT_LINE_WIDTHS[alert.severity] ?? GEO_ALERT_LINE_WIDTHS.warning;
  });
  return {
    length: alerts.length,
    attributes: {
      getPosition: { value: positions, size: 3 },
      getRadius: { value: radii, size: 1 },
      getLineColor: { value: lineColors, size: 4 },
      getLineWidth: { value: lineWidths, size: 1 },
    },
  };
}

function ringLayer(
  id: string,
  data: AlertRingData,
  opacity: number,
  modelMatrix: readonly number[] | undefined,
) {
  return new ScatterplotLayer({
    id,
    data: data as never,
    coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
    // The same absolute-elevation matrix as entity marks. The buffer carries
    // the entity's sampled DEM value (or the local terrain-plane fallback), so
    // the halo and icon cannot diverge when the camera pitches.
    modelMatrix: modelMatrix as never,
    // Pixels, not degrees: a facility has no extent, and a ring measured on
    // the ground would grow into a claim about an affected area.
    radiusUnits: "pixels",
    lineWidthUnits: "pixels",
    // Billboarded with the discs it rings. Flat in the ground plane, a ring
    // slides off its dot the moment the camera pitches.
    billboard: true,
    // Without this the ground clips every billboarded ring into a dome under
    // pitch, and the basemap's own depth write hides it behind buildings; see
    // ``geoDepth``.
    parameters: GEO_OVERLAY_PARAMETERS,
    stroked: true,
    filled: false,
    // Never pickable. The halo is drawn UNDER the node, and an alert ring that
    // swallowed the click would stop the operator selecting the very facility
    // it is pointing at.
    pickable: false,
    opacity,
  });
}

function routeLayer(
  id: string,
  data: readonly AlertRouteFeature[],
  opacity: number,
  modelMatrix: readonly number[] | undefined,
) {
  return new PathLayer<AlertRouteFeature>({
    id,
    data,
    coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
    modelMatrix: modelMatrix as never,
    getPath: (feature) => feature.path,
    getColor: (feature) => feature.color,
    getWidth: (feature) => feature.lineWidth,
    widthUnits: "pixels",
    widthMinPixels: 4,
    capRounded: true,
    jointRounded: true,
    pickable: false,
    parameters: GEO_OVERLAY_PARAMETERS,
    opacity,
  });
}

export interface GeoAlertRingBuffers {
  /** Everything below critical. Never animated. */
  steady: AlertRingData | null;
  /** The critical half, alone in its own buffer set so the pulse can change
   *  one layer PROP per frame instead of rewriting an alpha per alert. */
  critical: AlertRingData | null;
}

/**
 * The two buffer sets, split by severity.
 *
 * The split is what keeps an animating map free: the critical layer's
 * ``opacity`` changes per frame while its ``data`` reference does not, and
 * deck.gl compares ``data`` by reference, so nothing is re-uploaded. Built
 * once per alert set by the caller's memo, never per frame.
 */
export function buildGeoAlertRings(
  alerts: readonly GeoAlertOnMap[],
  /** See {@link buildAlertRingData}. Defaults to flat, which is correct only
   *  while the pane is drawing flat -- the caller owns that decision. */
  elevationFor: (alert: GeoAlertOnMap) => number = () => 0,
  radiusPx: number = GEO_ALERT_RADIUS_PX,
): GeoAlertRingBuffers {
  const steady = alerts.filter((alert) => alert.severity !== "critical");
  const critical = alerts.filter((alert) => alert.severity === "critical");
  return {
    steady:
      steady.length > 0
        ? buildAlertRingData(steady, elevationFor, radiusPx)
        : null,
    critical:
      critical.length > 0
        ? buildAlertRingData(critical, elevationFor, radiusPx)
        : null,
  };
}

export interface GeoAlertLayerOptions {
  rings: GeoAlertRingBuffers;
  routes?: GeoAlertRouteBuffers;
  /** Phase in [0, 1) for the critical ring's breath. Held constant while the
   *  tab is hidden, which is how the animation stops. */
  pulsePhase: number;
  /** The pane's ground matrix; see ``geoElevation``. */
  modelMatrix?: readonly number[];
  /**
   * The ground matrix for route paths. Route coordinates are road geometry
   * without a z component, so they need the same local ground-plane lift as
   * tracks. Rings use ``modelMatrix`` instead because their buffers carry
   * sampled absolute elevations.
   */
  routeModelMatrix?: readonly number[];
}

export interface GeoAlertLayerHandle {
  id: string;
  props: Record<string, unknown>;
}

/** The halo layers, or null when nothing is alerting. */
export function createGeoAlertLayers({
  rings,
  routes,
  pulsePhase,
  modelMatrix,
  routeModelMatrix = modelMatrix,
}: GeoAlertLayerOptions): GeoAlertLayerHandle[] | null {
  const layers: GeoAlertLayerHandle[] = [];
  if (routes?.steady.length) {
    layers.push(
      routeLayer(
        GEO_ALERT_ROUTE_LAYER_ID,
        routes.steady,
        1,
        routeModelMatrix,
      ) as unknown as GeoAlertLayerHandle,
    );
  }
  if (routes?.critical.length) {
    layers.push(
      routeLayer(
        GEO_ALERT_ROUTE_PULSE_LAYER_ID,
        routes.critical,
        alertPulseOpacity(pulsePhase),
        routeModelMatrix,
      ) as unknown as GeoAlertLayerHandle,
    );
  }
  if (rings.steady) {
    layers.push(
      ringLayer(
        GEO_ALERT_LAYER_ID,
        rings.steady,
        1,
        modelMatrix,
      ) as unknown as GeoAlertLayerHandle,
    );
  }
  if (rings.critical) {
    layers.push(
      ringLayer(
        GEO_ALERT_PULSE_LAYER_ID,
        rings.critical,
        alertPulseOpacity(pulsePhase),
        modelMatrix,
      ) as unknown as GeoAlertLayerHandle,
    );
  }
  return layers.length > 0 ? layers : null;
}
