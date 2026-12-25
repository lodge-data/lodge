/**
 * Geometry-bound shapes raised to a declared height: building footprints,
 * substations, yards drawn as massing on the terrain.
 *
 * WHY DECK AND NOT MAPLIBRE. A flat zone is ground and MapLibre drapes it (see
 * ``geoZoneLayer``). A raised shape is a solid, and it has to be PICKED like a
 * mark: clicking a building selects its entity exactly as clicking its
 * centroid dot does, card and app ``selectedEntityId`` included. A deck
 * ``PolygonLayer`` gets that for free through the pane's ordinary pick path,
 * because each datum carries ``entityId`` the same way every mark does.
 *
 * SEATED ON THE MAP'S OWN GROUND. Deck has no terrain to drape onto in this
 * pane, so every vertex carries an absolute altitude: the lowest terrain
 * sample under the footprint, read from the mesh MapLibre is drawing -- the
 * same authority ``useGeoTerrainElevations`` uses for the marks. The LOWEST,
 * because a building on a slope is cut into the hill, not floating off its
 * downhill corner. Until the mesh answers, the pane's scene plane stands in,
 * the same interim ground unsampled marks use.
 *
 * Shapes with no usable height stay with MapLibre as flat fills; the server
 * decides that (``extrusion`` is null) so a zero, negative, or missing height
 * never reaches the GPU as a sliver.
 */

import type { Layer, PickingInfo } from "@deck.gl/core";
import { PolygonLayer } from "@deck.gl/layers";

import { NO_VALUE_COLOR, rampColorAt, rampPosition } from "@lodge-labs/gpu-graph";
import { paletteColorAt, type Rgba } from "../nodeColorSource";

import { GEO_SOLID_PARAMETERS } from "./geoDepth";
import type { GeoStructure } from "./geoZonesApi";

export const GEO_EXTRUDED_ZONE_LAYER_ID = "lodge-geo-extruded-zones";

/** Vertices sampled per footprint for its ground. A campus footprint has a
 *  handful; a county-sized polygon would otherwise query the mesh thousands of
 *  times per settle. Evenly strided, so the lowest corner is still found on
 *  any shape a building could have. */
const GROUND_SAMPLES_PER_SHAPE = 64;

/** Solid alpha. Opaque enough to read as a mass, light enough that a mark
 *  behind a hall is not mistaken for a missing one when the camera orbits. */
const SOLID_ALPHA = 235;

/** Edge darkening for the wireframe, so adjacent halls of one colour read as
 *  separate buildings. */
const EDGE_SHADE = 0.55;

type Extrusion = NonNullable<GeoStructure["extrusion"]>;
type ExtrudedStructure = GeoStructure & { extrusion: Extrusion };

/** The drawn ground under a coordinate in metres, or null when unknown. */
type GroundAt = (location: [number, number]) => number | null;

/** A shape's colour by entity id; null or alpha 0 means it has none. */
type ColorFor = (entityId: string) => Rgba | null;

export interface ExtrudedZoneDatum {
  /** Read by the pane's shared pick resolution: click, hover card, context
   *  menu. One field, same name the marks use. */
  entityId: string;
  label: string;
  /** Rings of [lon, lat, altitude] with the altitude already at the base. */
  polygon: number[][][];
  /** Metres from base to top. */
  elevation: number;
}

/** Whether the server raised this shape. It decides (see the module
 *  docstring), so the client only asks whether it answered. */
export function isExtrudedStructure(
  structure: GeoStructure,
): structure is ExtrudedStructure {
  return structure.extrusion != null;
}

/**
 * The colour each colour-by shape resolves to, by entity id.
 *
 * Per entity type and property, because two types colouring by "status" are
 * two legends. Categorical values take palette slots in SORTED order, so a
 * category keeps its colour across refreshes and across viewers rather than
 * following the order rows arrive in. Numeric values sit on the sequential
 * ramp across that type's own range. A shape with no readable value takes the
 * no-value slate, which is on neither scale.
 */
export function zoneColorByEntity(
  structures: readonly GeoStructure[],
): Map<string, Rgba> {
  const groups = new Map<string, GeoStructure[]>();
  for (const structure of structures) {
    const color = structure.color;
    if (!color) continue;
    const key = `${structure.entity_type}\u0000${color.property}\u0000${color.scale}`;
    const group = groups.get(key);
    if (group) group.push(structure);
    else groups.set(key, [structure]);
  }
  const resolved = new Map<string, Rgba>();
  for (const group of groups.values()) {
    const scale = group[0]?.color?.scale;
    const colorOf =
      scale === "numeric" ? numericColors(group) : categoricalColors(group);
    for (const structure of group) {
      resolved.set(structure.entity_id, opaque(colorOf(structure.color?.value ?? null)));
    }
  }
  return resolved;
}

function opaque(color: readonly number[]): Rgba {
  return [color[0] ?? 0, color[1] ?? 0, color[2] ?? 0, 255];
}

function categoricalColors(
  group: readonly GeoStructure[],
): (value: string | number | null) => readonly number[] {
  const categories = [
    ...new Set(
      group
        .map((structure) => structure.color?.value)
        .filter((value): value is string => typeof value === "string"),
    ),
  ].sort();
  const slot = new Map(categories.map((value, index) => [value, index]));
  return (value) => {
    const index = typeof value === "string" ? slot.get(value) : undefined;
    return index === undefined ? NO_VALUE_COLOR : paletteColorAt(index);
  };
}

function numericColors(
  group: readonly GeoStructure[],
): (value: string | number | null) => readonly number[] {
  let min = Number.POSITIVE_INFINITY;
  let max = Number.NEGATIVE_INFINITY;
  for (const structure of group) {
    const value = structure.color?.value;
    if (typeof value !== "number" || !Number.isFinite(value)) continue;
    min = Math.min(min, value);
    max = Math.max(max, value);
  }
  return (value) =>
    typeof value === "number" && Number.isFinite(value)
      ? rampColorAt(rampPosition(value, min, max))
      : NO_VALUE_COLOR;
}

type Ring = number[][];

function polygonsOf(geometry: GeoStructure["geometry"]): Ring[][] {
  const coordinates = geometry.coordinates as unknown;
  if (!Array.isArray(coordinates)) return [];
  if (geometry.type === "Polygon") return [coordinates as Ring[]];
  if (geometry.type === "MultiPolygon") return coordinates as Ring[][];
  return [];
}

/** The lowest drawn ground under a footprint's outer rings, or null when the
 *  mesh has not answered for any sampled vertex. */
export function footprintGround(
  polygons: readonly Ring[][],
  groundAt: GroundAt,
): number | null {
  let total = 0;
  for (const polygon of polygons) total += polygon[0]?.length ?? 0;
  if (total === 0) return null;
  const stride = Math.max(1, Math.ceil(total / GROUND_SAMPLES_PER_SHAPE));
  let lowest: number | null = null;
  // One stride across every outer ring as if they were one list, without
  // copying their vertices into one. ``start`` is the ring's first vertex's
  // position in that list.
  let start = 0;
  for (const polygon of polygons) {
    const ring = polygon[0] ?? [];
    const first = (stride - (start % stride)) % stride;
    for (let index = first; index < ring.length; index += stride) {
      const lon = ring[index]?.[0];
      const lat = ring[index]?.[1];
      if (typeof lon !== "number" || typeof lat !== "number") continue;
      const ground = groundAt([lon, lat]);
      if (ground === null || !Number.isFinite(ground)) continue;
      lowest = lowest === null ? ground : Math.min(lowest, ground);
    }
    start += ring.length;
  }
  return lowest;
}

/** One datum per polygon part, every vertex seated at the shape's base. */
export function extrudedZoneData({
  structures,
  groundAt,
  fallbackGround,
}: {
  structures: readonly GeoStructure[];
  groundAt: GroundAt;
  /** Ground for a footprint the mesh has not answered for yet. */
  fallbackGround: number;
}): ExtrudedZoneDatum[] {
  const data: ExtrudedZoneDatum[] = [];
  for (const structure of structures) {
    if (!isExtrudedStructure(structure)) continue;
    const polygons = polygonsOf(structure.geometry);
    const ground = footprintGround(polygons, groundAt) ?? fallbackGround;
    const { height_m, base_m } = structure.extrusion;
    const base = ground + base_m;
    for (const polygon of polygons) {
      data.push({
        entityId: structure.entity_id,
        label: structure.label,
        polygon: polygon.map((ring) =>
          ring.map((vertex) => [vertex[0] ?? 0, vertex[1] ?? 0, base]),
        ),
        elevation: height_m - base_m,
      });
    }
  }
  return data;
}

/** A solid's fill: its colour at the solid alpha, the slate when it has none. */
export function solidFill(color: Rgba | null): Rgba {
  const hue = color && color[3] !== 0 ? color : NO_VALUE_COLOR;
  return [hue[0], hue[1], hue[2], SOLID_ALPHA];
}

/** A solid's wireframe edge: its fill, darkened and opaque. */
export function solidEdge(color: Rgba | null): Rgba {
  const fill = solidFill(color);
  return [
    Math.round(fill[0] * EDGE_SHADE),
    Math.round(fill[1] * EDGE_SHADE),
    Math.round(fill[2] * EDGE_SHADE),
    255,
  ];
}

export function createExtrudedZoneLayer({
  data,
  colorFor,
  onSelect,
}: {
  data: readonly ExtrudedZoneDatum[];
  /** Read per datum; a new function re-uploads colours only, not geometry. */
  colorFor: ColorFor;
  /** Selects the shape's entity; absent when selection is off (draw mode). */
  onSelect?: (entityId: string) => void;
}): Layer | null {
  if (data.length === 0) return null;
  return new PolygonLayer<ExtrudedZoneDatum>({
    id: GEO_EXTRUDED_ZONE_LAYER_ID,
    data: data as ExtrudedZoneDatum[],
    extruded: true,
    wireframe: true,
    filled: true,
    stroked: false,
    // Absolute altitudes on every vertex; see the module docstring.
    getPolygon: (datum) => datum.polygon,
    getElevation: (datum) => datum.elevation,
    getFillColor: (datum) => solidFill(colorFor(datum.entityId)),
    getLineColor: (datum) => solidEdge(colorFor(datum.entityId)),
    updateTriggers: { getFillColor: colorFor, getLineColor: colorFor },
    pickable: true,
    autoHighlight: true,
    highlightColor: [255, 255, 255, 70],
    // Solid geometry: it occludes and is occluded like the site models, and
    // the marks still draw over it because they never depth-test.
    parameters: GEO_SOLID_PARAMETERS,
    onClick: onSelect
      ? (info: PickingInfo<ExtrudedZoneDatum>) => {
          if (!info.object) return false;
          onSelect(info.object.entityId);
          return true;
        }
      : undefined,
  }) as unknown as Layer;
}
