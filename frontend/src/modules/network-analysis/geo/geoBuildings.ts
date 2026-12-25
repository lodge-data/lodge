/**
 * 3D buildings, from the basemap's own OpenStreetMap footprints.
 *
 * WHAT THIS IS: the real building polygon -- the outline somebody traced off
 * imagery or a municipal import -- extruded to a real height. The height comes
 * from OpenMapTiles' ``render_height``, which is the tagged height where OSM has
 * one and a level count times a storey height where it has that instead, and the
 * base comes from ``render_min_height``, which is what keeps a building on a
 * podium or a slope from starting underground.
 *
 * WHAT THIS IS NOT, stated because somebody will otherwise read it as a bug:
 * every roof is flat, because a footprint plus a height is a box; there is no
 * facade detail, no colour from the real building, no texture. And the height
 * COVERAGE is uneven -- dense downtowns are close to complete because they are
 * the most-mapped ground on earth, while suburbs and industrial parks are often
 * a tagged footprint with no height at all, which renders as a low massing block
 * rather than as nothing. A analyst comparing two skylines is comparing OSM's
 * coverage as much as the world's.
 *
 * That is the honest trade the pane makes: a massing model of the actual city,
 * on the actual footprints, with no licence cost and no third-party credential,
 * instead of photorealistic imagery the deployment cannot legally serve.
 *
 * WHICH SOURCE THE BUILDINGS COME FROM IS READ OFF THE STYLE, never hardcoded.
 * A published style names its vector source whatever it likes (OpenFreeMap's is
 * ``openmaptiles``), so this module finds the source by looking for the layer
 * the style ALREADY draws from the ``building`` source layer. A style with no
 * such layer gets no buildings and says so, rather than getting an extrusion
 * layer bound to a source id that does not exist -- which MapLibre reports as a
 * style error and draws as a map with no buildings and no explanation.
 */

import type { GeoStyleDocument, GeoStyleLayer } from "./geoMapStyle";
import type { GeoTheme } from "./geoBasemap";

export const GEO_BUILDINGS_LAYER_ID = "lodge-buildings-3d";

/** The OpenMapTiles source layer carrying building polygons. It is a schema
 *  name, not a style name, so it is the one string here that is safe to state:
 *  every OpenMapTiles-schema tile set uses it. */
export const BUILDING_SOURCE_LAYER = "building";

/**
 * Zoom at which buildings appear.
 *
 * The OpenMapTiles schema does not carry the building layer below 14 at all, so
 * a lower minimum would not draw more buildings, it would only make MapLibre
 * evaluate the layer against tiles that cannot satisfy it.
 */
export const BUILDINGS_MIN_ZOOM = 14;

/**
 * Massing colour and its lighting response, per theme.
 *
 * Grey on purpose. The buildings are CONTEXT: they say where the ground stops
 * and how tall the city is around a facility, and the analysis is the dots and
 * the links on top of them. A coloured or textured massing model would compete
 * with the one channel the pane uses to mean something.
 *
 * ``fill-extrusion-vertical-gradient`` is what makes a box read as a building
 * rather than as a solid slab: MapLibre darkens the lower part of each wall, so
 * adjacent blocks separate without an outline. It is the only shading these have
 * -- there is no light source in a MapLibre style to catch.
 */
const BUILDING_COLOR: Record<GeoTheme, string> = {
  // Just above each theme's ground so a block reads as standing ON the map
  // rather than as a hole cut in it, and well below the marks, which have to
  // win against a whole city of these.
  dark: "#39414f",
  light: "#d6d9e0",
};

/**
 * Opacity is 1, deliberately and non-negotiably.
 *
 * MapLibre renders fill-extrusion with a translucent pass when opacity is below
 * 1, and in that pass the faces of one building show through each other: the
 * far wall draws over the near one. It looks like a rendering bug because it is
 * one, and it is the single most common way a 3D basemap ends up looking cheap.
 */
const BUILDING_OPACITY = 1;

/**
 * Which source and source layer the style already draws buildings from.
 *
 * Null when the style has no building layer at all, which is a legitimate style
 * (a minimal or a satellite one) and not an error.
 */
export function buildingSourceRef(
  style: GeoStyleDocument,
): { source: string; sourceLayer: string } | null {
  for (const layer of style.layers ?? []) {
    if (layer["source-layer"] === BUILDING_SOURCE_LAYER && layer.source) {
      return { source: layer.source, sourceLayer: BUILDING_SOURCE_LAYER };
    }
  }
  return null;
}

/**
 * Where the extrusion layer goes: under the first SYMBOL layer.
 *
 * Place names and road shields must draw over the buildings. Appended to the
 * end instead, a downtown's towers would cover every label in the city centre,
 * which is precisely where an analyst is reading them. Returns the layer count
 * when a style has no symbol layers, which appends.
 */
export function buildingsInsertIndex(layers: readonly GeoStyleLayer[]): number {
  const index = layers.findIndex((layer) => layer.type === "symbol");
  return index === -1 ? layers.length : index;
}

/** The extrusion layer itself, bound to the style's own building source. */
export function geoBuildingsLayer(
  ref: { source: string; sourceLayer: string },
  theme: GeoTheme,
): GeoStyleLayer {
  return {
    id: GEO_BUILDINGS_LAYER_ID,
    type: "fill-extrusion",
    source: ref.source,
    "source-layer": ref.sourceLayer,
    minzoom: BUILDINGS_MIN_ZOOM,
    // ``hide_3d`` is the schema's own marker for a footprint that must not be
    // extruded -- building parts that would double up with their parent, and
    // roof outlines. Extruding them puts a second box inside the first.
    filter: ["!=", ["get", "hide_3d"], true],
    paint: {
      "fill-extrusion-color": BUILDING_COLOR[theme],
      // ``coalesce`` rather than a default in the schema: a footprint with no
      // height at all renders flat, which is honest about OSM's coverage. A
      // made-up storey count would put invented towers on a suburb.
      "fill-extrusion-height": ["coalesce", ["get", "render_height"], 0],
      "fill-extrusion-base": ["coalesce", ["get", "render_min_height"], 0],
      "fill-extrusion-opacity": BUILDING_OPACITY,
      "fill-extrusion-vertical-gradient": true,
    },
  };
}

/**
 * Whether the published style already extrudes something itself.
 *
 * The one question that decides whether this module runs at all. Liberty ships
 * ``building-3d``, authored by people who style maps for a living, and a second
 * extrusion over it draws every building TWICE: two colours, two heights, and
 * the depth buffer fighting along every wall.
 *
 * Deliberately not "does it have a layer named ``building-3d``". What makes a
 * second extrusion wrong is that the style already extrudes, whatever its
 * author happened to call the layer.
 */
export function styleExtrudesAlready(style: GeoStyleDocument): boolean {
  return (style.layers ?? []).some((layer) => layer.type === "fill-extrusion");
}

/**
 * The style with buildings in it -- unless it has none to bind to, or already
 * draws its own.
 *
 * Neither published style is a special case here, because the two facts pull in
 * opposite directions and this guard is what holds both:
 *
 *   Liberty   extrudes ``render_height`` itself from zoom 14. Left alone.
 *   Positron  ships 55 layers and NO extrusion at all, so a city renders flat.
 *
 * Leaving Positron flat and calling it the style's decision is defensible
 * cartography and the wrong product: a deployment on the light theme would have
 * no buildings, which is not a choice anybody here made. Injecting
 * unconditionally is the double-draw. Injecting only where the style declines
 * to extrude is the rule that is correct on both, and on the next style either
 * way without being told which kind it is.
 *
 * Copies, for the reason ``prepareGeoStyle`` copies: the fetched document is
 * held in state and handed to MapLibre, which keeps references into it.
 */
export function withGeoBuildings(
  style: GeoStyleDocument,
  theme: GeoTheme,
): GeoStyleDocument {
  if (styleExtrudesAlready(style)) return style;
  const ref = buildingSourceRef(style);
  if (!ref) return style;
  const layers = [...style.layers];
  layers.splice(buildingsInsertIndex(layers), 0, geoBuildingsLayer(ref, theme));
  return { ...style, layers };
}
