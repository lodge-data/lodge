/**
 * Whether the pane draws entity-type ICONS or plain dots, and why it changes
 * its mind.
 *
 * An icon is a better mark than a dot while there are few enough symbols to
 * read. Zoom changes the plated glyph's pixel size rather than removing its
 * identity: regional views get compact plates and site views get full-sized
 * ones. Only density switches the pane back to plain dots.
 *
 *   COUNT   the plates may cover ~20% of a 1200x800 pane, so the budget
 *           grows as regional plates shrink. Past that they start touching,
 *           and a field of touching icons is less legible than dots.
 *
 * THE THRESHOLDS ARE HYSTERETIC. A single threshold flips every frame for a
 * camera parked on it and for a window whose count oscillates by one across a
 * pan, and each flip swaps a whole layer -- deck tears down the old one and
 * uploads the new one's attributes. The gap between entering and leaving is
 * what makes that impossible; it is not a tuning refinement.
 */

export type GeoMarkMode = "dots" | "icons";

/**
 * Marks drawn as icons at once, at most, when every plate is full size.
 *
 * 320 plates of {@link GEO_ICON_SIZE_PX} cover 184,320 px, 19% of a 1200x800
 * reference pane: the same coverage argument ``networkDrawBudget`` makes with
 * ``MAX_NODE_COVERAGE_FRACTION``. A reference pane rather than the live one, so
 * dragging a splitter never changes the mark mode. This is also the FLOOR of
 * {@link geoIconCountBudget}: candidates are the whole scene, not the viewport,
 * so at site zoom (32 px plates) most are off-camera and the coverage argument
 * would overstate the crowding.
 */
export const GEO_ICON_COUNT_BUDGET = 320;

/** Leaving is looser than entering by 20%, so a window hovering at the budget
 *  does not swap layers on every pan. */
export const GEO_ICON_COUNT_RELEASE = 384;

/**
 * Marks drawn as icons at once, at most, at this zoom.
 *
 * Derived from the plate actually drawn: regional views draw 14 px locators
 * ({@link geoIconRadiusPx}), so about 940 of them fit the coverage that 320
 * full-size plates do. A fixed budget left a national network of ~350 airports
 * or depots on dots at every zoom.
 */
export function geoIconCountBudget(zoom: number): number {
  const diameter = geoIconRadiusPx(zoom) * 2;
  return Math.max(
    GEO_ICON_COUNT_BUDGET,
    Math.floor(geoIconCoveragePx() / (diameter * diameter)),
  );
}

/** The leaving threshold that pairs with {@link geoIconCountBudget}. */
export function geoIconCountRelease(zoom: number): number {
  return Math.floor(
    (geoIconCountBudget(zoom) * GEO_ICON_COUNT_RELEASE) / GEO_ICON_COUNT_BUDGET,
  );
}

/** Screen area the plates may cover, derived so it cannot drift from the
 *  budget and icon size it is defined by. A function because
 *  ``GEO_ICON_SIZE_PX`` is declared further down this module. */
function geoIconCoveragePx(): number {
  return GEO_ICON_COUNT_BUDGET * GEO_ICON_SIZE_PX * GEO_ICON_SIZE_PX;
}

/**
 * Zoom at which an icon starts to be worth drawing.
 *
 * Zoom does not disable declared identity. ``geoIconRadiusPx`` keeps regional
 * plates compact while this zero floor preserves their glyph and color.
 */
export const GEO_ICON_MIN_ZOOM = 0;

/** And the zoom it stops at, half a level lower, so a camera parked on the
 *  boundary does not oscillate. */
export const GEO_ICON_RELEASE_ZOOM = 0;

/** Largest plated-marker radius used at site scale. */
export const GEO_ICON_MAX_RADIUS_PX = 16;

/**
 * Radius of a plated entity glyph at this zoom.
 *
 * Regional maps need a locator, not a thumbtack: seven pixels keeps the color
 * and glyph visible without hiding whole districts. Site-scale maps grow to a
 * 16 px radius so the declared symbol is readable and easy to pick.
 */
export function geoIconRadiusPx(zoom: number): number {
  if (!Number.isFinite(zoom)) return 7;
  return Math.round(
    Math.min(GEO_ICON_MAX_RADIUS_PX, Math.max(7, 7 + (zoom - 8) * 3)),
  );
}

/** Dot scale at world zoom; the baked radii assume a regional frame. */
export const GEO_DOT_MIN_SCALE = 0.3;
/** Zoom at and below which dots sit at the minimum scale. */
export const GEO_DOT_MIN_ZOOM = 2;
/** Zoom at and above which dots draw at their baked (authored) size. */
export const GEO_DOT_FULL_ZOOM = 8;

/**
 * Multiplier over the baked dot radii at this zoom.
 *
 * Continental views shrink every disc together: 17k baked-minimum dots tile
 * a world frame otherwise. Note the deliberate tension with
 * ``geoIconRadiusPx`` above: plated marks FLOOR at 7px going outward because
 * a declared symbol must stay readable, while anonymous discs scale down to
 * density -- the two encode different promises.
 */
export function geoDotRadiusScale(zoom: number): number {
  if (!Number.isFinite(zoom)) return 1;
  const clamped = Math.max(GEO_DOT_MIN_ZOOM, Math.min(GEO_DOT_FULL_ZOOM, zoom));
  const t = (clamped - GEO_DOT_MIN_ZOOM) / (GEO_DOT_FULL_ZOOM - GEO_DOT_MIN_ZOOM);
  return GEO_DOT_MIN_SCALE + t * (1 - GEO_DOT_MIN_SCALE);
}

export interface GeoMarkModeInput {
  /** Camera zoom. */
  zoom: number;
  /** Marks the pane would draw as icons -- entities whose type declares one.
   *  NOT the window size: a 200k-node window where three types declare icons
   *  draws three types' worth of icons, and it is that number that decides
   *  whether they are legible. */
  iconCandidateCount: number;
  /** What the pane is drawing now. The decision is hysteretic, so it needs to
   *  know which side of the band it is on. */
  current: GeoMarkMode;
}

/**
 * The mark mode for this frame.
 *
 * Pure and total: every input maps to a mode, including a non-finite zoom,
 * which resolves to dots. A camera with no opinion about where it is has no
 * business drawing the more expensive mark.
 */
export function geoMarkMode({
  zoom,
  iconCandidateCount,
  current,
}: GeoMarkModeInput): GeoMarkMode {
  if (!Number.isFinite(zoom)) return "dots";
  // Nothing to draw as an icon is not a mode decision at all. Stated first so
  // a deployment whose types declare no icons never touches the thresholds and
  // never builds an atlas.
  if (iconCandidateCount <= 0) return "dots";

  if (current === "icons") {
    // Leaving takes the looser pair, so the mode is sticky in the direction
    // that costs nothing to stay in.
    return zoom >= GEO_ICON_RELEASE_ZOOM &&
      iconCandidateCount <= geoIconCountRelease(zoom)
      ? "icons"
      : "dots";
  }
  return zoom >= GEO_ICON_MIN_ZOOM &&
    iconCandidateCount <= geoIconCountBudget(zoom)
    ? "icons"
    : "dots";
}

/**
 * Edge length of one icon on screen, in pixels.
 *
 * Sized against the node discs rather than against the basemap: a mark has to
 * read as the same kind of thing whichever mode is on, so this is close to the
 * diameter of a mid-sized disc. Bigger reads as a pin dropped on the map and
 * starts occluding the ground it is describing; smaller stops being
 * identifiable, which is the entire point of using a glyph.
 */
export const GEO_ICON_SIZE_PX = 24;
