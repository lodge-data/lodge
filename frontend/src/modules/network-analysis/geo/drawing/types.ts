/**
 * Shapes for hand-rolled polygon drawing on the geographic pane.
 *
 * ``DrawnPolygon`` is carried over verbatim from the retired geographic
 * workspace (``fe8b75463^:frontend/src/modules/geographic/types.ts``). Keeping
 * the shape byte-identical is deliberate: ``geometry`` is already a GeoJSON
 * Polygon, so it is the region-select request body with no translation step,
 * and any persisted geographic-workspace snapshot still deserializes.
 */

/** ``[longitude, latitude]``, in that order, degrees, WGS84. */
export type LngLat = [number, number];

export const GEO_REGION_TONES = ["amber", "blue", "red", "green", "slate"] as const;
export type GeoRegionTone = (typeof GEO_REGION_TONES)[number];

export function isGeoRegionTone(value: unknown): value is GeoRegionTone {
  return typeof value === "string" && GEO_REGION_TONES.includes(value as GeoRegionTone);
}

export interface DrawnPolygon {
  id: string;
  name: string;
  geometry: {
    type: "Polygon";
    coordinates: LngLat[][];
  };
  use_as_filter: boolean;
  tone?: GeoRegionTone;
}

/**
 * ``pan`` hands every gesture to the map controller. ``draw`` accumulates
 * vertices into a draft ring. ``edit`` exposes per-vertex handles on the
 * selected zone for drag and delete.
 */
export type DrawingMode = "pan" | "draw" | "edit";

/** A vertex handle addressed for edit / drag / delete. */
export interface VertexRef {
  polygonId: string;
  /** Index into the ring EXCLUDING the repeated closing position. */
  index: number;
}

/**
 * The subset of deck.gl's ``PickingInfo`` the drawing handlers read. Declared
 * structurally so the drawing module does not have to agree with the pane on
 * a deck.gl version, and so the reducer is testable without a GL context.
 */
export interface GeoPointerInfo {
  index?: number;
  coordinate?: number[] | null;
  object?: unknown;
  layer?: { id: string; props?: { data?: unknown } } | null;
  /** Screen position, ``[x, y]`` in CSS pixels. deck.gl provides it on every
   *  pointer event; the geographic pane needs it to ask MapLibre what is under
   *  a click, because a MapLibre fill is not a deck pick target and can only
   *  be hit-tested by coordinate. */
  pixel?: [number, number] | null;
  /** Original browser gesture when deck.gl supplies it. Used to keep a
   *  secondary-button release from also executing the primary click path. */
  srcEvent?: { button?: number } | null;
}
