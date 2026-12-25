/**
 * Depth stances for the geographic pane's layers, and the decision behind them.
 *
 * The pane's deck.gl layers are drawn in a transparent analytical canvas above
 * MapLibre's city and terrain. They still carry an explicit depth stance for
 * deck-owned 3D layers, but MapLibre buildings can no longer swallow a mark.
 *
 * THE DECISION: THE MARKS STILL DO NOT DEPTH-TEST. A dot, a ring, a count
 * bubble, a name and an evidence arc are all drawn in front of the city,
 * always, whatever is geometrically between them and the camera.
 *
 * Why, since the alternative is the one that looks physically right:
 *
 * 1. AN OCCLUDED ENTITY IS A MISSING ENTITY. This pane is an analysis, not a
 *    scene. The placement badge says "2 of 3 placed" and the operator counts
 *    what is on screen against it. If a building can hide a facility, then how
 *    many entities are visible becomes a function of the camera's azimuth, and
 *    an analyst who orbits a site to look at it from the other side loses and
 *    regains marks with no cause they can see. The pane would be quietly
 *    lying about coverage, which is the one thing it may never do.
 *
 * 2. A MARK IS A READING ABOUT A PLACE, NOT A THING AT IT. The dot is not the
 *    building. It is anchored to a coordinate the way a label on a chart is
 *    anchored to a bar, and chrome is not occluded by the thing it describes.
 *    This is also why the marks are billboarded, and billboarding is what
 *    creates the conflict in the first place: a camera-facing quad centred on
 *    the ground plane has half its area below the ground, so under pitch those
 *    pixels fail a depth test and every facility renders as a dome, guillotined
 *    along its horizontal diameter. The pane had that bug, and it is why
 *    ``depthCompare: "always"`` is here rather than merely
 *    ``depthWriteEnabled: false``: not writing depth stops a marker occluding
 *    its neighbours, but only skipping the TEST stops the ground eating it.
 *
 * 3. THE HONEST COST IS PAID SOMEWHERE VISIBLE. What this stance loses is the
 *    ability to tell, from a mark alone, whether a facility is in front of or
 *    behind a tower. That reading is not free anywhere: it is what the CAMERA
 *    is for, and the pane gives the operator pitch and bearing precisely so
 *    they can move to a viewpoint where the question resolves. Losing depth
 *    order on a mark costs a judgement the operator can recover in one drag;
 *    losing the mark costs a fact they never learn.
 *
 * The marks do not WRITE depth either, which is the half of this that is about
 * the basemap rather than about the marks: writing depth would punch mark-shaped
 * holes into MapLibre's own depth buffer and make the buildings behind them
 * disappear.
 */

/** Chrome anchored to a coordinate: dots, rings, bubbles, counts, names.
 *  Never occluded by the ground or by the city, and never occluding each other
 *  -- the order among them is the layer stack, which the pane has already
 *  decided deliberately. */
export const GEO_OVERLAY_PARAMETERS = {
  depthCompare: "always",
  depthWriteEnabled: false,
} as const;

/** Links between two coordinates. Same stance as the marks for the same
 *  reasons, and one more: an arc between two facilities is drawn as a curve
 *  ABOVE the ground, so depth-testing it against a city would clip it into
 *  fragments at every block it passes over -- and a relationship that is
 *  visible in pieces reads as several relationships. */
export const GEO_LINK_PARAMETERS = GEO_OVERLAY_PARAMETERS;

/** Real geometry drawn by deck rather than by the basemap: an optional 3D tile
 *  set, an asset model.
 *
 *  The ORDINARY stance, stated rather than left to a default so that it reads
 *  next to the two exceptions above and cannot change under a minor version
 *  bump with no diff here. This is the only family in the pane allowed to
 *  occlude anything, and it has to: in deck's own overlay depth buffer, a mesh
 *  that did not depth-test would draw over the buildings in front of it, and
 *  one that did not write depth would let the buildings behind it draw over
 *  it. */
export const GEO_SOLID_PARAMETERS = {
  depthCompare: "less-equal",
  depthWriteEnabled: true,
} as const;
