/**
 * The density surface, drawn by MapLibre rather than by deck.
 *
 * WHY IT MOVED. deck's ``HeatmapLayer`` builds its surface with
 * ``TextureTransform`` -- it renders the weights to a texture, finds the peak in
 * a second pass, then draws. Multi-pass render-to-texture does not work inside
 * an INTERLEAVED ``MapboxOverlay``, which shares MapLibre's WebGL context and
 * render loop: the layer constructs, reports its full point count, and draws
 * nothing, announcing itself only as
 *
 *     luma.gl: Binding weightsTexture not set: Not found in shader layout.
 *
 * on the console. Nothing throws and no status turns false, which is why this
 * survived the move to MapLibre unnoticed until someone looked at the mode.
 *
 * The deck overlay is intentionally non-interleaved for the same reason: the
 * analysis marks must remain legible above the grey city context. This surface
 * is still delegated to MapLibre so its heatmap stays in the basemap stack,
 * beneath the analytical marks.
 *
 * So the surface is delegated to MapLibre, which is the same call already made
 * for building extrusions: where MapLibre owns a capability natively, use it,
 * and keep deck for the graph. MapLibre's heatmap is single-pass, composites
 * correctly under pitch and terrain, and sits in the layer stack UNDER the
 * marks rather than over them.
 */

import type { Map as MapLibreMap } from "maplibre-gl";

import { rampCssGradient, SEQUENTIAL_RAMP } from "@lodge-labs/gpu-graph";
import type { GeoScene } from "./geoScene";
import { isNodePlaced } from "./geoScene";

export const GEO_HEATMAP_SOURCE_ID = "lodge-heat-source";
export const GEO_HEATMAP_LAYER_ID = "lodge-heat";

/** Kernel radius in screen pixels. Half a cluster bubble: a stack of entities
 *  on one campus should read as a warm spot, not a continent-wide bloom. */
const HEATMAP_RADIUS_PX = 24;

/** Intensity by zoom. MapLibre sums every kernel under a pixel, so a dozen
 *  entities at one address saturate the ramp at any zoom where they overlap;
 *  a low continental intensity keeps the surface a gradient rather than a
 *  blot, and it rises as the zoom pulls the kernels apart. */
const HEATMAP_INTENSITY_BY_ZOOM = [
  "interpolate",
  ["linear"],
  ["zoom"],
  2,
  0.25,
  8,
  0.6,
  14,
  1,
] as const;

/**
 * The ramp, as MapLibre's ``heatmap-color`` interpolation.
 *
 * Built from ``SEQUENTIAL_RAMP`` -- the same array the pane's legend bar is
 * serialized from -- so the surface and the bar cannot drift apart. Stop 0 must
 * be fully transparent or the whole world is tinted with the ramp's first
 * colour instead of just the places entities are.
 */
export function heatmapColorRamp(): unknown[] {
  const stops: unknown[] = [
    "interpolate",
    ["linear"],
    ["heatmap-density"],
    0,
    "rgba(0,0,0,0)",
  ];
  const last = SEQUENTIAL_RAMP.length - 1;
  for (let index = 0; index <= last; index += 1) {
    const [r, g, b] = SEQUENTIAL_RAMP[index];
    // The first real stop starts just above zero: at exactly 0 it would fight
    // the transparent stop above it and MapLibre rejects duplicate inputs.
    const at = index === 0 ? 0.01 : index / last;
    stops.push(at, `rgb(${r},${g},${b})`);
  }
  return stops;
}

/** Every placed entity as one point feature. */
export function heatmapFeatureCollection(scene: GeoScene): {
  type: "FeatureCollection";
  features: Array<{
    type: "Feature";
    geometry: { type: "Point"; coordinates: [number, number] };
    properties: Record<string, never>;
  }>;
} {
  const features = [];
  for (let index = 0; index < scene.nodeCount; index += 1) {
    if (!isNodePlaced(scene, index)) continue;
    const from = index * 3;
    features.push({
      type: "Feature" as const,
      geometry: {
        type: "Point" as const,
        coordinates: [
          scene.nodePositions[from] ?? 0,
          scene.nodePositions[from + 1] ?? 0,
        ] as [number, number],
      },
      properties: {} as Record<string, never>,
    });
  }
  return { type: "FeatureCollection", features };
}

/**
 * Put the surface on the map, or take it off.
 *
 * Idempotent in both directions, because it runs from an effect that re-fires
 * on every scene change: adding a source that exists throws, and removing one
 * that does not throws just as loudly.
 *
 * The layer is inserted BENEATH the first symbol layer, so place names stay
 * readable through the surface -- the same rule the building extrusion follows,
 * and for the same reason: the basemap's labels are what make the density mean
 * a place rather than a blob.
 */
export function syncGeoHeatmap(
  map: MapLibreMap,
  scene: GeoScene | null,
  active: boolean,
): void {
  if (!map.isStyleLoaded()) return;
  const hasLayer = Boolean(map.getLayer(GEO_HEATMAP_LAYER_ID));
  const hasSource = Boolean(map.getSource(GEO_HEATMAP_SOURCE_ID));

  if (!active || !scene) {
    if (hasLayer) map.removeLayer(GEO_HEATMAP_LAYER_ID);
    if (hasSource) map.removeSource(GEO_HEATMAP_SOURCE_ID);
    return;
  }

  const data = heatmapFeatureCollection(scene);
  if (data.features.length === 0) {
    if (hasLayer) map.removeLayer(GEO_HEATMAP_LAYER_ID);
    if (hasSource) map.removeSource(GEO_HEATMAP_SOURCE_ID);
    return;
  }

  if (hasSource) {
    const source = map.getSource(GEO_HEATMAP_SOURCE_ID);
    // setData rather than remove-and-add: re-adding the source would drop the
    // layer with it and restart the fade on every data change.
    (source as { setData?: (value: unknown) => void }).setData?.(data);
  } else {
    map.addSource(GEO_HEATMAP_SOURCE_ID, { type: "geojson", data });
  }

  const layers = map.getStyle()?.layers ?? [];
  const firstSymbol = layers.find((layer) => layer.type === "symbol")?.id;
  if (!map.getLayer(GEO_HEATMAP_LAYER_ID)) {
    map.addLayer(
      {
        id: GEO_HEATMAP_LAYER_ID,
        type: "heatmap",
        source: GEO_HEATMAP_SOURCE_ID,
        paint: {
          // Every entity counts once. This is a density of THINGS, not a
          // weighting by any metric the pane happens to have -- a weighted
          // surface would claim a meaning the mode does not carry.
          "heatmap-weight": 1,
          "heatmap-intensity": HEATMAP_INTENSITY_BY_ZOOM as never,
          "heatmap-color": heatmapColorRamp() as never,
          "heatmap-radius": HEATMAP_RADIUS_PX,
          "heatmap-opacity": 0.7,
        },
      },
      firstSymbol,
    );
  } else if (firstSymbol) {
    // Style and terrain updates may rebuild the basemap stack around custom
    // layers. Reassert the density surface immediately before labels so land
    // and terrain cannot be inserted above it while place names stay legible.
    map.moveLayer(GEO_HEATMAP_LAYER_ID, firstSymbol);
  }
}

/** CSS gradient for the pane's density legend, from the same ramp the surface
 *  is built from, so the bar cannot drift from what is drawn. */
export const GEO_HEATMAP_CSS_GRADIENT = rampCssGradient(SEQUENTIAL_RAMP);
