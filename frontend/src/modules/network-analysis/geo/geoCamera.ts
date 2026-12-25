/**
 * The geographic pane's camera stance.
 *
 * The pane is a 3D scene, not a flat map with a 3D mode. There is no toggle,
 * because a toggle asks the operator to decide something the camera already
 * knows: at continental range a pitched Web Mercator view smears the far half
 * of the frame into a horizon that carries no data, and at facility range a
 * flat overhead view throws away the one axis that distinguishes a building
 * from its footprint. Pitch is therefore a function of zoom -- earned on
 * descent -- and the operator's own pitch and bearing, once they set them, are
 * respected rather than recomputed.
 *
 * Everything here is pure. The camera is the single most disorienting thing a
 * map can get wrong, so its rules are testable without a Deck.
 */

import { geoFitViewState, type GeoViewportBounds } from "./geoCoordinates";

/** Below this zoom the view is flat. A whole-planet or continental frame
 *  pitched even slightly puts most of its pixels into a horizon, and the
 *  Mercator distortion that is merely wrong at high latitude becomes visibly
 *  wrong when you can see it edge-on. */
export const FLAT_ZOOM = 4;

/**
 * Zoom at which the ramp reaches its working pitch.
 *
 * It was 12 -- a viewport covering a few blocks -- so the camera arrived at a
 * site flat and only tilted once the operator was already on top of it. That
 * was tuned when the ground was a flat vector sheet, where tilt bought nothing
 * until you were close enough to read relief.
 *
 * The ground has real buildings on it now, and a city reads as one from a whole
 * metro away: at zoom 9 a tilted frame already shows a downtown standing up out
 * of its suburbs, which is exactly the fact an operator flies to a site to
 * check. Reaching the working pitch three levels earlier is what makes the map
 * read as a place rather than as a diagram that acquires depth late.
 */
export const PITCHED_ZOOM = 9;

/** Pitch held from ``PITCHED_ZOOM`` inward.
 *
 *  Raised with the buildings. At 50 degrees a tower is a shape on the ground;
 *  the angle at which a skyline reads as a skyline -- facades visible, heights
 *  comparable against each other rather than against the map -- is nearer 55,
 *  and the extra five degrees cost only a little more of the frame to sky.
 *
 *  Held FLAT from here rather than easing further in. An earlier version ramped
 *  on towards a separate ceiling across the remaining zoom levels, but the fit
 *  tops out two levels short of the camera's own maximum, so the whole
 *  reachable range bought under half a degree -- a branch, a constant and two
 *  tests to move the camera by an amount nobody can see. */
export const WORKING_PITCH = 55;

/**
 * The pane's hard pitch ceiling, stated to the map's constructor.
 *
 * It was 60 because past roughly that angle deck's far plane ran beyond the
 * deepest basemap tile and the frame filled with stretched imagery. That reason
 * is gone: MapLibre draws the horizon it can reach and fades the rest into sky
 * rather than smearing a tile across it, and with terrain and extrusions in the
 * scene the low-angle view is the one that carries the most information -- a
 * street-level look down an avenue at 70 degrees is a legitimate thing to want
 * over a city.
 *
 * Still short of MapLibre's own 85. Past about 70 the near plane starts clipping
 * into the ground the camera is standing on, and more than half the frame is
 * sky, which is expensive to draw and carries no data.
 *
 * Stated as a constructor option rather than clamped after the fact for the
 * reason the zoom range is: the map constrains pitch and then derives the rest
 * of the camera from the constrained value, so a caller that clamps afterwards
 * has moved the camera rather than limited it.
 */
export const MAX_PITCH = 70;

/**
 * The pitch a freshly fitted camera should adopt at ``zoom``.
 *
 * Flat below {@link FLAT_ZOOM}, a straight ramp to {@link WORKING_PITCH} at
 * {@link PITCHED_ZOOM}, and {@link WORKING_PITCH} from there inward. Linear
 * rather than eased because the ramp is crossed by a fit, not by a drag: it is
 * not animated, so its shape is never seen -- only its endpoints are.
 *
 * A non-finite zoom yields 0. A camera with no opinion about where it is has
 * no business asserting an angle.
 */
export function fitPitch(zoom: number): number {
  if (!Number.isFinite(zoom)) return 0;
  if (zoom <= FLAT_ZOOM) return 0;
  if (zoom >= PITCHED_ZOOM) return WORKING_PITCH;
  const progress = (zoom - FLAT_ZOOM) / (PITCHED_ZOOM - FLAT_ZOOM);
  return WORKING_PITCH * progress;
}

/** Whether a bearing is close enough to north that the compass should read as
 *  reset. Deck emits bearings with floating-point drift after a rotate
 *  gesture, so an exact test would leave the compass permanently "rotated". */
export function isBearingNorth(bearing: number): boolean {
  if (!Number.isFinite(bearing)) return true;
  return Math.abs(normalizeBearing(bearing)) < 0.5;
}

/** A bearing folded into (-180, 180]. Deck accumulates bearing across repeated
 *  drags, so an unfolded value grows without bound and a naive comparison
 *  against 0 never matches after a few full turns.
 *
 *  Deliberately not ``wrapLongitude``, whose arithmetic is identical: a
 *  bearing is not a longitude, and coupling them would make a change to the
 *  meaning of the longitude limit silently rotate the map. */
export function normalizeBearing(bearing: number): number {
  if (!Number.isFinite(bearing)) return 0;
  const wrapped = ((bearing + 180) % 360 + 360) % 360 - 180;
  // ``-180`` and ``180`` are the same heading; prefer the positive one so the
  // control never flickers between them at the fold.
  return wrapped === -180 ? 180 : wrapped;
}

/**
 * The camera that frames ``bounds``: where to stand, how far out, and at what
 * angle.
 *
 * One function because it is one answer. The range and the tilt are not two
 * decisions -- the tilt is a CONSEQUENCE of the range, and splitting them left
 * "what camera fits these bounds" answered half in a projection helper and
 * half in a React effect, with only the effect knowing both halves.
 *
 * It deliberately returns NO BEARING. Rotation is the operator's: they line
 * the map up with a runway, a coastline, a plant axis, and spinning it back to
 * north because a window loaded would undo that for a reason they cannot see.
 * The absence is the policy -- a caller spreading this over its previous view
 * state preserves the heading by construction rather than by remembering to.
 */
export function geoFitCamera(
  bounds: GeoViewportBounds,
  size: { width: number; height: number },
  options: { maxZoom?: number; paddingPx?: number } = {},
): { longitude: number; latitude: number; zoom: number; pitch: number } {
  const fitted = geoFitViewState(bounds, size, options);
  return { ...fitted, pitch: fitPitch(fitted.zoom) };
}

/** Pitch clamped to what the pane can actually draw.
 *
 *  The slider is already bounded by its own markup and a dragged pitch is
 *  bounded by the controller, so this is not the statement of the ceiling --
 *  it is the guard on the one place a raw number enters the view state, and it
 *  is what turns a missing slider value into a flat camera rather than a NaN
 *  one that blanks the pane. */
export function clampPitch(pitch: number): number {
  if (!Number.isFinite(pitch)) return 0;
  return Math.min(MAX_PITCH, Math.max(0, pitch));
}

/**
 * Identity under which the pane frames an artifact.
 *
 * One fit per project, and another on an explicit refit: the artifact's own
 * revision is deliberately NOT part of it. A live project revises with every
 * materialization that completes -- many times an hour once syncs run -- and
 * a key that carried the revision yanked the operator's camera back to the
 * world fit mid-zoom each time. Nodes that arrive after the first fit land
 * inside the camera the operator chose, like nodes loaded by a pan.
 */
export function geoArtifactFitKey(projectId: string, fitToken: number): string {
  return `${projectId}:${fitToken}`;
}
