/**
 * Mirroring the camera between MapLibre and the pane.
 *
 * MapLibre owns the camera now, but the pane's labels, cluster query, window
 * request and graticule are all functions of the viewport, so the camera is
 * read back into React state on every move. That is a loop, and a loop with a
 * float in it: the map reports a centre, React stores it, the sync effect
 * compares and writes it back, and the write is not bit-identical to the read.
 * Left alone the pane would fight itself for the length of every drag.
 *
 * The rule that breaks it is here, and it is here rather than inline in the
 * hook because it is exactly the kind of thing that stops working silently: a
 * tolerance that is too tight reintroduces the fight, one that is too loose
 * eats a camera move the operator made.
 */

import type { MapViewState } from "@deck.gl/core";

/**
 * How close two cameras have to be to count as the same one.
 *
 * All three are far below anything a person can see or produce: 1e-9 degrees
 * of latitude is a tenth of a millimetre on the ground, and the smallest zoom
 * step a wheel notch produces is around 1e-2. So no camera move an operator can
 * make is swallowed, and the float noise a round trip introduces is.
 */
export const GEO_CAMERA_EPSILON = {
  degrees: 1e-9,
  zoom: 1e-6,
  angle: 1e-6,
} as const;

/** Whether two cameras are the same camera. Null on either side is NOT the
 *  same camera: it means the map has not reported one yet, and the pane's
 *  first view state has to reach it. */
export function sameGeoCamera(
  a: MapViewState | null,
  b: MapViewState | null,
): boolean {
  if (!a || !b) return false;
  return (
    Math.abs(a.longitude - b.longitude) < GEO_CAMERA_EPSILON.degrees &&
    Math.abs(a.latitude - b.latitude) < GEO_CAMERA_EPSILON.degrees &&
    Math.abs(a.zoom - b.zoom) < GEO_CAMERA_EPSILON.zoom &&
    Math.abs((a.pitch ?? 0) - (b.pitch ?? 0)) < GEO_CAMERA_EPSILON.angle &&
    Math.abs((a.bearing ?? 0) - (b.bearing ?? 0)) < GEO_CAMERA_EPSILON.angle
  );
}

/** The map's camera, structurally typed so this is exercisable without a GL
 *  context and so the only MapLibre surface the pane depends on is the four
 *  getters it actually calls. */
export interface GeoCameraSource {
  getCenter: () => { lng: number; lat: number };
  getZoom: () => number;
  getPitch: () => number;
  getBearing: () => number;
}

export function readGeoCamera(map: GeoCameraSource): MapViewState {
  const centre = map.getCenter();
  return {
    longitude: centre.lng,
    latitude: centre.lat,
    zoom: map.getZoom(),
    pitch: map.getPitch(),
    bearing: map.getBearing(),
  };
}
