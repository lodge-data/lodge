/**
 * The one way a mark gets its height: the ground the map is drawing under it.
 *
 * Every deck mark in the geographic pane (dots, cluster bubbles, the spiderfy
 * fan) is a reading about a coordinate and stands ON the ground there; see
 * ``geoDepth`` for why nothing can swallow it. Grounding a set of positions is
 * also where identity is decided: a settle that moved nothing must not rebuild
 * a layer stack, so callers compare against what they drew last time.
 */

import { groundHeightAt, type TerrainGround } from "./useGeoTerrainElevations";

export type GeoMarkPosition = [number, number] | [number, number, number];
export type GroundedPosition = [number, number, number];

/** How far the ground under a mark must move before the mark is redrawn. */
export const GROUND_CHANGE_METRES = 0.25;

/**
 * ``position`` on the drawn ground, or on ``fallback`` (the camera-centre
 * plane) while the mesh cannot answer for it.
 */
export function groundedPosition(
  ground: TerrainGround,
  position: GeoMarkPosition,
  fallback: number,
): GroundedPosition {
  const [lon, lat] = position;
  return [lon, lat, groundHeightAt(ground, [lon, lat]) ?? fallback];
}

/** Whether any position's ground moved past the tolerance since ``before``. */
export function groundMoved(
  before: readonly GroundedPosition[] | undefined,
  after: readonly GroundedPosition[],
): boolean {
  if (!before || before.length !== after.length) return true;
  return after.some(
    (position, index) =>
      Math.abs((before[index]?.[2] ?? Number.NaN) - position[2]) >= GROUND_CHANGE_METRES,
  );
}
