/**
 * Screen-space label decluttering, shared by graph and map views.
 *
 * A view that draws every label it is handed becomes unreadable wherever its
 * nodes are dense: a cluster's worth of long names lands on the same few
 * hundred pixels and composites into a solid block that hides both the names
 * and the graph beneath them. A count cap cannot fix that, because the same
 * forty labels are sparse in one view and illegible in another, so any fixed
 * number is wrong at one zoom or the other. Overlap is a screen-space question
 * and has to be answered in screen space.
 *
 * The answer is a greedy placement: walk candidates from the most prominent
 * down, keep one if its box is still clear, drop it if it is not. Greedy is not
 * merely the cheap choice, it is the stable one. Solving for the largest set
 * that fits can swap which of two labels survives in response to a third
 * arriving elsewhere, which reads as flicker; greedy guarantees a label kept at
 * some zoom is still kept when a lower-priority neighbour appears.
 *
 * What is shared and what is not
 * ------------------------------
 * The placement, the priority order and the glyph metrics are common: graph
 * and map views render through deck.gl's TextLayer in the same monospaced face, with
 * the same anchoring. What differs is only the projection (a map view is Web
 * Mercator over lon/lat, the other is a linear camera over layout
 * coordinates), so callers hand in already-projected pixel anchors and this module never
 * learns which view it is serving.
 *
 * What this module needs from a caller is uniform pixel anchors AT CALL TIME.
 * How dearly a caller buys them is the caller's business, and the two differ:
 *
 *   - a graph view projects into uniform WORLD pixels, which at a given
 *     zoom are invariant under panning, so it only redoes this when zoom
 *     changes;
 *   - a map view projects through a real viewport, because a pitched
 *     camera compresses the far half of the frame and overlap there is NOT
 *     invariant under panning or rotation. It pays for that by quantizing its
 *     whole camera (a map view must do this itself).
 *
 * Which is worth stating precisely because of what it costs to get wrong:
 * deck.gl compares layer ``data`` by reference, so a caller that hands back a
 * fresh array every frame re-uploads every attribute the layer owns. A caller
 * that cannot make its anchors cheap must make them CHANGE RARELY instead.
 *
 * Why not deck.gl's CollisionFilterExtension
 * ------------------------------------------
 * It should be. It does this on the GPU against the layer's real glyph
 * geometry, needing none of the metrics below. It renders NOTHING in this
 * build: a plain ScatterplotLayer measured 529,820 lit pixels with the filter
 * off and 0 with it on, on a real GPU, with three well-separated points. Every
 * fragment fails the collision map's picking-colour match. If a future deck.gl
 * upgrade fixes it, this module should go.
 */

/**
 * What a label is competing as.
 *
 * ``pinned`` is what a user pointed at: the selection, the hover. It is
 * drawn whatever it overlaps, because a filter that can discard the name you
 * just clicked is worse than no filter. ``priority`` is the focused
 * neighbourhood, which outranks every ambient name but still yields to
 * overlap. Pinning a whole neighbourhood would restore the smear this exists
 * to prevent, since focusing a hub can promote hundreds of nodes at once.
 */
export type LabelTier = "pinned" | "priority" | "ambient";

const TIER_RANK: Record<LabelTier, number> = {
  ambient: 0,
  priority: 1,
  pinned: 2,
};

/**
 * How prominent a name is, for deciding who survives an overlap.
 *
 * Compared field by field rather than folded into one number. An arithmetic
 * encoding (tier floors plus a weighted degree) has to keep every tier's
 * range disjoint from the ones below, and degree is bounded only by the node
 * count, so a hub in a large graph silently overflows its tier and outranks
 * the label a user explicitly selected. Comparing in order cannot do
 * that, whatever the magnitudes.
 */
export interface LabelRank {
  tier: LabelTier;
  /** Connection count: the primary key.
   *
   *  Connectivity rather than drawn size, because radius follows whichever
   *  metric the graph is SIZED by, which a user chooses freely. Sized by
   *  mention count, a hub wired to four hundred things can draw smaller than a
   *  much-mentioned leaf, and ranking on size alone would drop the hub's name
   *  and keep the leaf's. The node holding the graph together stays named. */
  degree: number;
  /** Drawn radius: the tiebreak. Between nodes of EQUAL degree, the bigger dot
   *  wins, which is both defensible and what the eye already expects. */
  radius: number;
}

export function compareLabelRank(a: LabelRank, b: LabelRank): number {
  return (
    TIER_RANK[b.tier] - TIER_RANK[a.tier] ||
    b.degree - a.degree ||
    b.radius - a.radius
  );
}

/**
 * The face both views draw in, and the leading they draw it with.
 *
 * Owned here rather than by either layer because the advance below is only
 * correct FOR this family: monospaced faces share one advance, and Monaco's
 * is 0.6em. A view that set a proportional family would silently invalidate
 * every box this module measures, with no compile error and no failing test,
 * so the value and the assumption that depends on it live together. Font
 * SIZE stays per-view: map labels are drawn larger, because they
 * compete with a basemap rather than with a void.
 */
export const LABEL_FONT_FAMILY = "Monaco, monospace";
export const LABEL_LINE_HEIGHT = 1;

/** Advance width of one narrow glyph, as a fraction of the font size. */
const NARROW_ADVANCE_EM = 0.6;
/** Advance for glyphs the family above has no coverage for. They fall back to a system
 *  face, and the East Asian and emoji ones are full-width there. Measuring
 *  those at Monaco's advance under-reserves their box by a third, which puts
 *  the smear back for exactly the datasets whose names are written in them. */
const WIDE_ADVANCE_EM = 1;

/** Codepoint ranges that render full-width in the fallback faces: CJK
 *  ideographs and their extensions, kana, Hangul, full-width forms, and the
 *  emoji and symbol blocks. */
const WIDE_RANGES: readonly (readonly [number, number])[] = [
  [0x1100, 0x115f], // Hangul Jamo
  [0x2e80, 0x303e], // CJK radicals, Kangxi, CJK symbols
  [0x3041, 0x33ff], // Kana, Hangul compatibility, CJK compatibility
  [0x3400, 0x4dbf], // CJK Extension A
  [0x4e00, 0x9fff], // CJK Unified Ideographs
  [0xa000, 0xa4cf], // Yi
  [0xac00, 0xd7a3], // Hangul syllables
  [0xf900, 0xfaff], // CJK compatibility ideographs
  [0xfe30, 0xfe6f], // CJK compatibility forms
  [0xff00, 0xff60], // Full-width forms
  [0xffe0, 0xffe6], // Full-width signs
  [0x1f300, 0x1faff], // Emoji and pictographs
  [0x20000, 0x3fffd], // CJK Extensions B and beyond
];

function isWideCodepoint(codepoint: number): boolean {
  return WIDE_RANGES.some(
    ([low, high]) => codepoint >= low && codepoint <= high,
  );
}

/**
 * How wide a label is, in ems.
 *
 * Iterated by CODEPOINT, not by ``String.length``. Length counts UTF-16 code
 * units, so an astral character (an emoji, a rarer ideograph) counts twice
 * and a name made of them would reserve double the room it needs.
 */
export function labelWidthEm(text: string): number {
  let width = 0;
  for (const character of text) {
    width += isWideCodepoint(character.codePointAt(0) ?? 0)
      ? WIDE_ADVANCE_EM
      : NARROW_ADVANCE_EM;
  }
  return width;
}

/**
 * Longest label drawn, in glyphs.
 *
 * A display cap, not a data one: the full name stays on the node and in
 * every panel that reports it, and canonical names run to 512 characters. Two
 * reasons to bound what a view DRAWS. A 512-glyph name is thousands of pixels
 * of text claiming a corridor across the whole viewport, and ``characterSet:
 * "auto"`` grows a single shared font atlas that only ever accumulates: it is
 * capped at 1024px wide and grows in height, so a few thousand distinct
 * ideographs push it past the 16384px texture limit and labels stop rendering.
 */
export const LABEL_MAX_GLYPHS = 64;

/** The label as drawn: bounded, and ellipsized so the cut is visible rather
 *  than looking like the name simply ends there. */
export function labelDisplayText(text: string): string {
  const glyphs = Array.from(text);
  if (glyphs.length <= LABEL_MAX_GLYPHS) return text;
  return `${glyphs.slice(0, LABEL_MAX_GLYPHS - 1).join("")}…`;
}

/**
 * The pixel size of a label's box at a given font size.
 *
 * Shared so a view cannot measure its boxes differently from the way it draws
 * its glyphs. Two separate measurements drift: one applies the line height
 * and the other drops it.
 */
export function labelBoxSize(
  text: string,
  fontSize: number,
): { width: number; height: number } {
  return {
    width: labelWidthEm(text) * fontSize,
    height: fontSize * LABEL_LINE_HEIGHT,
  };
}

/**
 * Zoom steps a label pass is recomputed at.
 *
 * Quantized because zoom is what decides how often a label layer re-uploads
 * its glyphs. The surviving set is already a step function of zoom (labels
 * pop at overlap thresholds either way), so rounding does not add popping, it
 * moves each pop to the nearest step, cutting rebuilds during a wheel gesture
 * by roughly 80%.
 *
 * Eighths and not quarters. A quarter step misprojects boxes by 2^0.125, about
 * 9%, which on a long name is more than the ``LABEL_GAP_X_PX`` slack below --
 * so marginal pairs would visibly touch between steps. At eighths the error is
 * about 4.4% and stays inside the gap. Tied to that gap, which is why it lives
 * beside it.
 */
const LABEL_ZOOM_STEPS_PER_UNIT = 8;

export function quantizeLabelZoom(zoom: number): number {
  return Math.round(zoom * LABEL_ZOOM_STEPS_PER_UNIT) / LABEL_ZOOM_STEPS_PER_UNIT;
}

/**
 * Clear space demanded around each label, in pixels.
 *
 * Boxes that merely fail to intersect still read as one run of text when they
 * are a pixel apart, so survivors are separated rather than just
 * non-overlapping. The horizontal figure is larger because labels are wide and
 * short: two names side by side need a gap to read as two names, while stacked
 * lines are already separated by their own leading.
 */
const LABEL_GAP_X_PX = 6;
const LABEL_GAP_Y_PX = 3;

/** Where a label sits, in whatever uniform pixel space the caller projected
 *  into. Anchored to match both views' layers, which draw with
 *  ``getTextAnchor: "middle"`` and ``getAlignmentBaseline: "top"``: centred on
 *  ``x``, hanging below ``y`` plus the layer's own pixel offset. */
export interface LabelAnchor {
  x: number;
  y: number;
  /** The layer's ``getPixelOffset`` in y, which clears the node's own disc. */
  offsetY: number;
  /** Rendered size in pixels. Width is normally ``labelWidthEm`` times the
   *  font size; height is the font size, since both views leave
   *  ``lineHeight`` at 1. */
  width: number;
  height: number;
}

interface LabelBox {
  minX: number;
  maxX: number;
  minY: number;
  maxY: number;
}

function overlaps(a: LabelBox, b: LabelBox): boolean {
  return (
    a.minX < b.maxX && b.minX < a.maxX && a.minY < b.maxY && b.minY < a.maxY
  );
}

function boxFor(anchor: LabelAnchor): LabelBox {
  const top = anchor.y + anchor.offsetY;
  return {
    minX: anchor.x - anchor.width / 2 - LABEL_GAP_X_PX,
    maxX: anchor.x + anchor.width / 2 + LABEL_GAP_X_PX,
    minY: top - LABEL_GAP_Y_PX,
    maxY: top + anchor.height + LABEL_GAP_Y_PX,
  };
}

export interface DeclutterSpec<T> {
  /** Where the label sits, in a uniform pixel space at the current zoom. */
  anchor: (item: T) => LabelAnchor;
  /** Labels that must be drawn whatever they overlap: the ones a user
   *  pointed at. They still claim their boxes, so others yield to them. */
  pinned?: (item: T) => boolean;
}

/**
 * The subset of ``items`` that can be drawn without overlapping.
 *
 * ``items`` must already be ordered by descending priority. That order cannot
 * change with the camera, so sorting belongs with whatever builds the
 * candidates, once per data or selection change, rather than here, which
 * reruns on zoom.
 *
 * The scan is over labels already PLACED rather than over all candidates,
 * which is what keeps this linear in practice: placed labels are bounded by
 * how many boxes fit on a screen, so a dense view does less work per candidate
 * than a sparse one. A uniform grid was measured against it and lost in the
 * dense case that motivated this (22.8us against 18.8us), winning only when
 * nearly everything survives; the worst case here is under 1% of a frame.
 * Revisit only if a candidate budget passes a couple of thousand.
 */
export function declutterLabels<T>(
  items: readonly T[],
  spec: DeclutterSpec<T>,
): T[] {
  if (items.length === 0) return [];

  const kept: T[] = [];
  const placed: LabelBox[] = [];
  for (const item of items) {
    const anchor = spec.anchor(item);
    // A non-finite anchor makes a NaN box, and NaN fails every comparison in
    // the overlap test, so such a label would neither be blocked nor block
    // anything, and a non-finite ZOOM would take every box that way at once
    // and filter nothing. Fail toward showing what was explicitly asked for
    // rather than toward the smear this exists to prevent.
    if (!Number.isFinite(anchor.x) || !Number.isFinite(anchor.y)) {
      if (spec.pinned?.(item)) kept.push(item);
      continue;
    }
    const box = boxFor(anchor);
    if (spec.pinned?.(item)) {
      placed.push(box);
      kept.push(item);
      continue;
    }
    if (placed.some((other) => overlaps(box, other))) continue;
    placed.push(box);
    kept.push(item);
  }
  return kept;
}
