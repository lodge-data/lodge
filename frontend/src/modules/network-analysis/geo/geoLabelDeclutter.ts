/**
 * The geographic pane's adapter onto the shared label declutter.
 *
 * Everything about WHICH label survives an overlap lives in
 * ``declutterLabels`` from ``@lodge-labs/gpu-graph``. This file only says where
 * a geographic label lands in pixels.
 *
 * That used to be a Mercator world-pixel projection reading only ``zoom``,
 * which was correct while the pane drew flat: Mercator applies one uniform
 * scale at a given zoom, so the pixel offset between two coordinates does not
 * depend on where the camera is centred, and the surviving set was a function
 * of the candidates and the zoom alone.
 *
 * PITCH BREAKS THAT INVARIANT, and it breaks it silently. Under a tilted
 * camera the same two facilities overlap or do not depending on where they sit
 * in the frustum -- near the bottom of the frame they are far apart, near the
 * horizon they compress into each other -- so a world-pixel test would keep
 * declaring a ridge full of names legible while the screen showed one grey
 * smear. Bearing breaks it too: a rotation changes which axis two labels are
 * separated along. So the anchors now come from a real ``WebMercatorViewport``
 * projection, the same one deck.gl uses to place the glyphs.
 *
 * The cost is that panning now changes the answer, which the old design
 * specifically avoided because deck.gl compares ``data`` by reference and a
 * per-frame rebuild re-uploads every glyph. Two things keep that bounded:
 *
 *   1. The camera is QUANTIZED before it reaches here (see
 *      ``quantizeGeoLabelCamera``), so a drag crosses a handful of cells
 *      rather than emitting a new key every frame.
 *   2. Declutter chooses WHICH labels are drawn; deck.gl still projects each
 *      surviving label itself, on the GPU, from its true lon/lat. So a set
 *      chosen against a camera a few pixels stale is a slightly stale CHOICE,
 *      never a misplaced label. Nothing drifts on screen.
 *
 * Culling is now worth doing for the same reason it was not before. It used to
 * reintroduce a pan dependency for no gain; the pan dependency is now
 * unavoidable, and off-screen candidates under pitch are exactly the ones that
 * pile up against the horizon and steal boxes from facilities the operator can
 * actually see.
 */

import { WebMercatorViewport } from "@deck.gl/core";

import { declutterLabels, quantizeLabelZoom } from "@lodge-labs/gpu-graph";
import { mercatorWorldSize } from "./geoCoordinates";
import type { GeoLabelDatum } from "./geoNodeLayers";

/** Pitch quantum, in degrees. A tilt gesture crosses these; between them the
 *  chosen set is held. Fine enough that the compression against the horizon is
 *  tracked, coarse enough that a slow drag does not re-upload glyphs. */
export const LABEL_PITCH_STEP_DEGREES = 5;

/** Bearing quantum, in degrees. Coarser than pitch because rotation changes
 *  the separation AXIS rather than the separation scale, which the box test
 *  tolerates far better. */
export const LABEL_BEARING_STEP_DEGREES = 15;

/** How finely the camera centre is tracked, as a fraction of the viewport.
 *  An eighth means a full-width pan recomputes eight times rather than once
 *  per frame. */
const LABEL_CENTRE_STEPS_PER_VIEWPORT = 8;

/** How far outside the viewport a label may sit and still claim a box, in
 *  pixels. A name whose anchor is just off-frame still has half its text on
 *  screen, so it has to keep competing; well beyond that it is only stealing
 *  boxes from what the operator can see. */
const LABEL_CULL_MARGIN_PX = 96;

/** The camera a declutter pass runs against. A plain shape rather than a
 *  ``MapViewState`` so the pure test can build one without deck. */
export interface GeoLabelCamera {
  longitude: number;
  latitude: number;
  zoom: number;
  pitch: number;
  bearing: number;
  width: number;
  height: number;
}

/**
 * The camera rounded to the grid the declutter is memoized on.
 *
 * Quantizing the CENTRE as well as the angles is what stops a drag from
 * rebuilding the label layer on every frame. The centre grid scales with the
 * viewport so the behaviour does not change with pane size -- a four-up cell
 * and a full-screen map cross the same number of cells for the same gesture.
 */
export function quantizeGeoLabelCamera(camera: GeoLabelCamera): GeoLabelCamera {
  const zoomStep = quantizeLabelZoom(camera.zoom);
  const worldPixels = mercatorWorldSize(zoomStep);
  // Degrees of centre movement per quantum, from the viewport's own size in
  // world pixels. Mercator's vertical scale varies with latitude, so the
  // latitude figure is approximate near the poles -- which is fine, because it
  // only decides HOW OFTEN the set is recomputed, never where a label lands.
  const centreQuantum = (span: number, px: number) =>
    (span * Math.max(px, 1)) / (worldPixels * LABEL_CENTRE_STEPS_PER_VIEWPORT);
  return {
    longitude: quantize(camera.longitude, centreQuantum(360, camera.width)),
    latitude: quantize(camera.latitude, centreQuantum(180, camera.height)),
    zoom: zoomStep,
    pitch: quantize(camera.pitch, LABEL_PITCH_STEP_DEGREES),
    bearing: quantize(camera.bearing, LABEL_BEARING_STEP_DEGREES),
    width: camera.width,
    height: camera.height,
  };
}

function quantize(value: number, step: number): number {
  if (!Number.isFinite(value) || !Number.isFinite(step) || step <= 0) return 0;
  return Math.round(value / step) * step;
}

/**
 * The subset of ``labels`` that can be drawn without overlapping, as seen from
 * ``camera``.
 *
 * ``labels`` must already be ordered by descending priority, which is what
 * ``buildGeoLabels`` returns.
 *
 * A candidate behind the camera plane is dropped in the CANDIDATE pass rather
 * than left to the box test. Behind the camera a perspective projection
 * mirrors the point back into frame, so such a label would arrive with a
 * plausible on-screen anchor and evict a facility that is genuinely visible --
 * a wrong answer rather than a slow one, which is why it is a cull and not an
 * optimization.
 */
export function declutterGeoLabels(
  labels: readonly GeoLabelDatum[],
  camera: GeoLabelCamera,
): GeoLabelDatum[] {
  if (labels.length === 0) return [];
  if (camera.width <= 0 || camera.height <= 0) return [];

  const viewport = new WebMercatorViewport({
    longitude: camera.longitude,
    latitude: camera.latitude,
    zoom: camera.zoom,
    pitch: camera.pitch,
    bearing: camera.bearing,
    width: camera.width,
    height: camera.height,
  });

  // Projected once per candidate, up front, so the box scan never re-projects
  // and a culled candidate costs one projection rather than a place attempt.
  const anchored: { label: GeoLabelDatum; x: number; y: number }[] = [];
  for (const label of labels) {
    // Projected as a 3D position on purpose. ``project`` returns a depth only
    // when it is given one, and the depth is the ONLY reliable way to tell a
    // point in front of the camera from one behind it: a perspective
    // projection mirrors what is behind back into plausible-looking pixel
    // coordinates. Measured against deck 9.3 at 60 degrees of pitch, ground in
    // front returns roughly 0.85-0.93 and everything past the horizon or
    // behind the camera returns above 1.
    const projected = viewport.project([
      label.position[0],
      label.position[1],
      0,
    ]);
    const x = projected[0];
    const y = projected[1];
    const depth = projected[2];
    if (!Number.isFinite(x) || !Number.isFinite(y)) continue;
    if (!Number.isFinite(depth) || depth < 0 || depth > 1) continue;
    if (
      x < -LABEL_CULL_MARGIN_PX ||
      y < -LABEL_CULL_MARGIN_PX ||
      x > camera.width + LABEL_CULL_MARGIN_PX ||
      y > camera.height + LABEL_CULL_MARGIN_PX
    ) {
      continue;
    }
    anchored.push({ label, x, y });
  }

  // Decluttered over the ANCHORED entries rather than over the labels, so the
  // projection each one already carries is read straight off it. Passing the
  // labels through instead needed a side Map to find the projection again, and
  // a fallback for a lookup that could not miss.
  return declutterLabels(anchored, {
    anchor: (entry) => ({
      x: entry.x,
      y: entry.y,
      offsetY: entry.label.offset[1],
      // Measured once by ``buildGeoLabels``, not here: the box is constant per
      // candidate while this pass now reruns on pan, tilt and rotate as well
      // as zoom, and the width scan is per-codepoint.
      ...entry.label.box,
    }),
    pinned: (entry) => entry.label.rank.tier === "pinned",
  }).map((entry) => entry.label);
}
