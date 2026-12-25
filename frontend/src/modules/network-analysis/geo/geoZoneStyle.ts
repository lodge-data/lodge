/**
 * How a zone is drawn, and what each drawing asserts.
 *
 * A geofence is the first thing this pane draws that is a REGION rather than a
 * mark. Everything else here is anchored to a coordinate and sized in pixels,
 * because a facility has no extent in degrees. A zone does: it is a piece of
 * the world, its extent IS the claim, and drawing it in pixels would make the
 * area it asserts change with the zoom.
 *
 * ---------------------------------------------------------------------------
 * THE FILL MUST NOT HIDE WHAT IS INSIDE IT
 * ---------------------------------------------------------------------------
 * The entire point of a zone is what it contains -- which facilities are in the
 * exclusion area, which trucks are inside the dwell fence. A solid fill defeats
 * the feature it is drawing. So the boundary carries the weight and the fill is
 * a wash: enough to say "this region is a thing" at a glance, not enough to
 * compete with a mark standing on it.
 *
 * Alpha is used HERE, unlike everywhere else in this pane, and the difference
 * is real rather than an exception. ``geoEvidence`` refuses alpha because a
 * translucent LINE over dark water and over a bright block reads as two
 * different strengths, and an analyst is asked to compare those lines. Nobody
 * compares two zone fills: the fill is a region wash whose only job is to be
 * subordinate to everything drawn over it, and subordinate is exactly what
 * alpha is good at.
 *
 * ---------------------------------------------------------------------------
 * ZONE KIND IS A DECLARATION AND IS DRAWN AS ONE
 * ---------------------------------------------------------------------------
 * ``zone_kind`` is one of four values an operator chose, and each means
 * something different to the rules that act on it. An exclusion zone drawn like
 * an inclusion zone is a map that fails the moment somebody reads it under
 * pressure -- which is when a geofence map is read.
 *
 * Colour carries it, and colour alone is a deliberate limitation worth stating:
 * a dashed boundary would be a second channel, and MapLibre can dash a line, so
 * this is a place a later change could legitimately add one. What it must not
 * do is DROP the colour distinction on the grounds that the label says which
 * kind it is -- a label is not readable at the zoom where the shape is.
 *
 * The four are given hues that already mean something in this pane rather than
 * a fresh vocabulary:
 *
 *   exclusion  the evidence palette's warning amber. Keep out is the only kind
 *              whose violation is an alarm, and amber is what this pane already
 *              uses for the thing you must go and check.
 *   inclusion  the calm cyan the source-backed arcs use. A settled boundary.
 *   dwell      violet, the one hue not otherwise spoken for here, because
 *              dwell is about TIME rather than about permission and borrowing
 *              either of the above would imply a permission it does not carry.
 *   corridor   slate. A route's shape is context for the assets moving along
 *              it, and it is the kind most likely to be large enough to cover
 *              the viewport.
 *
 * An unrecognised or missing kind draws in the neutral slate rather than
 * picking one of the four. The pane must never assert a permission the ontology
 * did not declare, and "I do not know what kind this is" is a legitimate state.
 *
 * That branch is DEFENSIVE rather than routine: the route carries zone_kind,
 * and ``create_geofence`` refuses anything outside the four, so an unknown kind
 * cannot arrive through the product. It stays because this route serves any
 * geometry-bound object and a route drawn through it later has no zone kind at
 * all -- which is absence rather than a gap.
 */

import type { GeoTheme } from "./geoBasemap";

/** The kinds ``geofences.py`` declares. Stated here as a closed union so an
 *  unrecognised value from the wire is a TYPE error at the boundary rather
 *  than a silent fallthrough in a paint expression. */
export type GeoZoneKind = "inclusion" | "exclusion" | "dwell" | "corridor";

export const GEO_ZONE_KINDS: readonly GeoZoneKind[] = [
  "inclusion",
  "exclusion",
  "dwell",
  "corridor",
];

export interface GeoZoneStyle {
  /** Boundary ink. Fully opaque: the outline is the mark. */
  line: string;
  /** Region wash. Deliberately faint; see the module docstring. */
  fill: string;
  /** Boundary width in pixels. In PIXELS while the shape is in degrees,
   *  because a boundary is a line on a map rather than a wall with a
   *  thickness: a metre-wide stroke vanishes at region zoom and swallows the
   *  zone at street zoom. */
  lineWidthPx: number;
}

/**
 * Fill alpha, as a fraction.
 *
 * Low enough that a facility disc, an icon and a name all stay legible on top
 * of it, which is the requirement the fill exists to serve rather than defeat.
 * Stated once and shared by every kind, so the KIND is carried by hue alone and
 * two zones of different kinds never read as different strengths of the same
 * claim.
 */
const ZONE_FILL_ALPHA = 0.12;

/**
 * Boundary width in pixels.
 *
 * ONE WIDTH, because there is one state. This carried an active/inactive pair
 * until the read route was checked: a fence's state is ``active`` or
 * ``archived``, there is no inactive fence, and archived ones never reach the
 * client -- the candidate SQL requires ``archived_at IS NULL``. So the second
 * width was driven by a value that cannot arrive, which is a dead branch
 * dressed as a design decision.
 *
 * If an inactive state is ever added, the thing to change is the width and not
 * the hue: a fence whose rules are off is still an exclusion zone, and losing
 * the colour would make the map forget what kind of place it is.
 */
export const GEO_ZONE_LINE_WIDTH_PX = 2;

function rgba(rgb: readonly [number, number, number], alpha: number): string {
  return `rgba(${rgb[0]},${rgb[1]},${rgb[2]},${alpha})`;
}

/** Per theme, per kind, as RGB triples. Both themes are stated so neither is
 *  the one that was tuned and neither is the one that was inherited. */
const ZONE_HUE: Record<GeoTheme, Record<GeoZoneKind | "unknown", [number, number, number]>> =
  {
    dark: {
      exclusion: [251, 176, 52],
      inclusion: [125, 211, 252],
      dwell: [196, 149, 250],
      // Route corridors must remain legible over the neutral basemap and the
      // relationship arcs; a clear cyan is the map's route vocabulary.
      corridor: [56, 189, 248],
      unknown: [148, 163, 184],
    },
    light: {
      exclusion: [180, 83, 9],
      inclusion: [2, 132, 199],
      dwell: [126, 58, 191],
      corridor: [71, 85, 105],
      unknown: [71, 85, 105],
    },
  };

/** Whether a value off the wire is a kind this pane knows how to draw. */
export function isGeoZoneKind(value: unknown): value is GeoZoneKind {
  return (
    typeof value === "string" &&
    (GEO_ZONE_KINDS as readonly string[]).includes(value)
  );
}

/**
 * The style for one zone.
 *
 * ``kind`` is whatever arrived, including null and including a string this
 * build has never heard of -- both draw neutral rather than being coerced into
 * one of the four.
 */
/**
 * The style for a zone whose colour comes from its entity's mark rather than
 * a declared kind. The wash and line share the kind styles' alpha and width,
 * so a warning polygon beside a geofence reads as two zones, not a zone and
 * a tint.
 */
export function geoZoneStyleFromColor(color: readonly [number, number, number]): GeoZoneStyle {
  const hue: readonly [number, number, number] = [color[0], color[1], color[2]];
  return {
    line: rgba(hue, 1),
    fill: rgba(hue, ZONE_FILL_ALPHA),
    lineWidthPx: GEO_ZONE_LINE_WIDTH_PX,
  };
}

export function geoZoneStyle(kind: unknown, theme: GeoTheme): GeoZoneStyle {
  const hue = ZONE_HUE[theme][isGeoZoneKind(kind) ? kind : "unknown"];
  return {
    line: rgba(hue, 1),
    fill: rgba(hue, ZONE_FILL_ALPHA),
    lineWidthPx: GEO_ZONE_LINE_WIDTH_PX,
  };
}

