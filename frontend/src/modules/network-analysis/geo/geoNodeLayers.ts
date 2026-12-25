/**
 * Node and label layers for the geographic pane.
 *
 * Positions arrive as ``Float64Array`` triples on ``getPosition``. deck.gl's
 * ``DataColumn`` sees a float64 value on an fp64 attribute and splits it into
 * ``instancePositions`` plus ``instancePositions64Low`` itself, which is what
 * carries the packed artifact's precision all the way to the shader. Handing
 * it a ``Float32Array`` instead would quantize longitudes to roughly a metre
 * near the meridian and nearly two past 128 degrees.
 */

import { COORDINATE_SYSTEM } from "@deck.gl/core";
import { ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import type { GeoTheme } from "./geoBasemap";
import type { GeoNodeBinaryData, GeoScene } from "./geoScene";
import { GEO_FOCUS_LABEL_BUDGET } from "./geoScene";
import {
  compareLabelRank,
  LABEL_LINE_HEIGHT,
  labelBoxSize,
  selectTopIndices,
  type LabelRank,
  type LabelTier,
} from "@lodge-labs/gpu-graph";
import { GEO_OVERLAY_PARAMETERS } from "./geoDepth";

export const GEO_NODE_LAYER_ID = "network-geo-nodes";
export const GEO_SELECTION_LAYER_ID = "network-geo-selection";
export const GEO_LABEL_LAYER_ID = "network-geo-labels";

export const LABEL_NODE_GAP_PX = 5;

/**
 * Label font size for this pane. Larger than the projection pane's, because
 * these names compete with a basemap rather than with a void.
 *
 * Leading and conservative screen-space boxes are shared with the declutter
 * pass. The map uses a compact sans face on an opaque nameplate;
 * the relational canvas keeps its monospaced audit treatment.
 */
export const GEO_LABEL_FONT_SIZE = 11;
export const GEO_LABEL_MAX_GLYPHS = 36;

/**
 * Label ink and nameplate, tuned against the basemap rather than against a
 * void.
 *
 * The projection pane draws labels on black, where a 230-alpha white is
 * plenty. A map does not have that luxury: a basemap varies between water, land
 * and a dense interchange under a single facility name. A glyph outline still
 * lets all of that detail show through the letterforms and produces the noisy
 * doubled text the old map showed. A compact opaque plate gives every surviving
 * collision-aware label one stable reading surface instead.
 */
const GEO_LABEL_INK: [number, number, number, number] = [255, 255, 255, 255];
const GEO_LABEL_BACKGROUND: [number, number, number, number] = [
  15, 23, 42, 238,
];
const GEO_LABEL_BACKGROUND_PADDING: [number, number] = [5, 3];
const GEO_LABEL_FONT_FAMILY = "Inter, ui-sans-serif, system-ui, sans-serif";

function geoLabelDisplayText(text: string): string {
  const glyphs = Array.from(text);
  if (glyphs.length <= GEO_LABEL_MAX_GLYPHS) return text;
  return `${glyphs.slice(0, GEO_LABEL_MAX_GLYPHS - 1).join("")}…`;
}

export function geoLabelBoxSize(text: string): {
  width: number;
  height: number;
} {
  const measured = labelBoxSize(text, GEO_LABEL_FONT_SIZE);
  return {
    width: measured.width + GEO_LABEL_BACKGROUND_PADDING[0] * 2,
    height: measured.height + GEO_LABEL_BACKGROUND_PADDING[1] * 2,
  };
}

/** Cap on ambient label CANDIDATES, not on labels drawn.
 *
 *  A count cap cannot answer the question that actually makes a map unreadable,
 *  which is whether two labels land on the same pixels. Sixty labels are sparse
 *  across a state and an illegible smear inside one metro, and lowering the
 *  number just trades an unreadable map for an uninformative one. Overlap is
 *  resolved in screen space by ``declutterGeoLabels``, so this bound exists
 *  only to cap the work of decoding label strings; that pass decides which of
 *  these candidates survive at the current zoom. */
export const GEO_AMBIENT_LABEL_BUDGET = 400;

/**
 * How many labels may be pinned at once.
 *
 * Pinned labels skip the overlap test, so the set has to be bounded or the
 * bypass becomes the bug it was written to prevent. ``pinnedIds`` is the
 * overlay set, and region select puts its whole result in there -- up to the
 * server's hundred-thousand cap. Unbounded, that draws a hundred thousand
 * names unconditionally (the smear, fully restored) and makes every ambient
 * candidate scan a hundred thousand placed boxes, which measured in the
 * hundreds of milliseconds per zoom step.
 *
 * Bounded, the guarantee still covers what it was written for: a selection is
 * normally one node, and a lassoed region is not something an operator pointed
 * at name-by-name. The best-connected few keep their names; the rest are still
 * ringed by the selection layer. Matches ``GEO_FOCUS_LABEL_BUDGET``, which
 * bounds the neighbourhood for the same reason.
 */
export const GEO_PINNED_LABEL_BUDGET = GEO_FOCUS_LABEL_BUDGET;

export interface GeoLabelDatum {
  id: string;
  /** The node this label names. Carried so the focus split does not have to
   *  look it up by id on every zoom frame. */
  nodeIndex: number;
  label: string;
  /** Lon/lat/elevation. The third component is the node's own ground
   *  elevation, so a name rides with the mark it belongs to rather than
   *  staying on deck's scene plane. */
  position: [number, number, number];
  offset: [number, number];
  /** Rendered size in pixels, measured ONCE here from the same string the
   *  layer draws.
   *
   *  It lives on the datum rather than being computed by the declutter pass
   *  because it is constant per candidate -- the string is fixed and the font
   *  size is a module constant -- while the declutter pass now reruns whenever
   *  the CAMERA crosses a quantum, which a pitched map does on pan, tilt and
   *  rotate rather than on zoom alone. Measuring there charged a per-codepoint
   *  width scan of every candidate to every camera move; measured here it is
   *  charged once per scene, where it already belonged. */
  box: { width: number; height: number };
  /** What this label competes as, and on what. Compared by
   *  ``compareLabelRank``: tier first, then connections, then drawn size. */
  rank: LabelRank;
}

export interface GeoNodeLayerOptions {
  scene: GeoScene;
  onClick?: (nodeIndex: number) => void;
  /** Draw a SUBSET of the scene instead of all of it, under its own layer id.
   *
   *  The cluster mode's lone entities come through here rather than through a
   *  second ScatterplotLayer of their own. Sharing the buffers was not enough:
   *  a facility that stands alone at one zoom and joins a bubble at the next
   *  must look identical either way, and two literal prop lists agree only
   *  until someone adds a prop to one of them. */
  id?: string;
  data?: GeoNodeBinaryData;
  /** Column-major, from ``geoElevationModelMatrix``. Undefined leaves the
   *  marks on deck's scene plane, which is where they were before the
   *  elevation column existed. */
  modelMatrix?: number[];
  /** Multiplier over the baked per-node pixel radii. The scene bakes radii
   *  once (rebuilding buffers per gesture is the cost this avoids); the zoom
   *  response lives here as a uniform instead, so continental views shrink
   *  the discs without re-uploading anything. */
  radiusScale?: number;
}

export function createGeoNodeLayer({
  scene,
  onClick,
  id = GEO_NODE_LAYER_ID,
  data,
  modelMatrix,
  radiusScale = 1,
}: GeoNodeLayerOptions) {
  return new ScatterplotLayer({
    id,
    // No radiusMinPixels floor here, deliberately: hidden nodes are baked
    // with radius 0 and a pixel floor would resurrect them as invisible
    // (alpha-0) 1.5px PICK TARGETS -- deck.gl picking ignores fragment alpha.
    radiusScale,
    // The 1px rim shrinks with the disc, or a world-zoom dot is ~70% rim and
    // the colour encoding collapses to a sub-pixel core.
    lineWidthScale: radiusScale,
    // Turns the absolute mark elevation in the position buffer into an
    // altitude above deck's scene plane. A UNIFORM, so the buffer it corrects
    // is never rebuilt when the camera moves; see ``geoElevation``. deck types
    // this as a math.gl Matrix4Like; a plain 16-number array is the documented
    // column-major form and is what the project module multiplies.
    modelMatrix: modelMatrix as never,
    // The scene's own wrapper, never a fresh literal around it: deck.gl
    // compares ``data`` by reference and would re-upload every attribute.
    data: (data ?? scene.nodeAttributes) as never,
    coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
    // Pixel radii: a facility has no extent in degrees, and a world-sized
    // disc would grow into an area claim the data never made.
    radiusUnits: "pixels",
    lineWidthUnits: "pixels",
    // Discs face the camera for the same reason their radius is in pixels: a
    // facility has no extent in degrees, so it must not foreshorten into an
    // ellipse when the camera tilts. Flat discs would also make the size
    // metric unreadable, since apparent area would then encode how far up the
    // frame a facility happened to sit.
    billboard: true,
    // Without this the ground clips every disc into a dome under pitch; see
    // ``geoDepth``.
    parameters: GEO_OVERLAY_PARAMETERS,
    filled: true,
    stroked: true,
    pickable: true,
    onClick: onClick
      ? (info) => {
          if (info.index >= 0) onClick(info.index);
        }
      : undefined,
  });
}

export interface GeoLabelArgs {
  scene: GeoScene;
  /** Never dropped, by overlap or by budget: the selection, the hover. The
   *  set an operator pointed at directly, which is why it is usually one. */
  pinnedIds?: readonly string[];
  /** Ranked above every ambient label but still subject to overlap: the
   *  focused neighbourhood. */
  priorityIds?: readonly string[];
  /** The same rank, for a caller that already holds scene indices -- the
   *  cluster view's lone entities. Taking ids there would resolve indices to
   *  ids only for this function to resolve them straight back, twice through
   *  the scene's id map, on every camera frame. */
  priorityIndices?: readonly number[];
  /** Whether the ambient pass runs -- the top-K over the whole window, the
   *  names nobody pointed at.
   *
   *  Off for the aggregate map modes, and it has to be a switch rather than an
   *  empty priority list: the ambient pass ranks over every node in the scene,
   *  including the thousands a bubble is standing in for. Left on under a
   *  cluster map it would scatter names across a map that is deliberately not
   *  drawing the entities they belong to. */
  includeAmbient?: boolean;
}

/** Whether a node carries a name worth drawing. The id repeated back as a
 *  label is not a name, and ``__overview:`` nodes are the server's synthetic
 *  aggregates. */
function hasDrawableLabel(scene: GeoScene, nodeIndex: number): boolean {
  const text = scene.getNodeLabel(nodeIndex).trim();
  if (!text || text.startsWith("__overview:")) return false;
  return text !== scene.getNodeId(nodeIndex);
}

/**
 * Labels for the most prominent nodes plus any explicitly prioritised ones
 * (selection, path, hover). Priority labels never count against the budget:
 * an operator who clicked a facility must see its name.
 *
 * The ambient set is a bounded top-K over the radius, which already encodes
 * the active size metric. Ranking the whole window to keep 60 of it was an
 * ``n log n`` sort over every node on every pan, and at 200k nodes it also
 * decoded a label string for each survivor. ``selectTopIndices`` only asks for
 * a label once a node is already inside the budget.
 */
export function buildGeoLabels({
  scene,
  pinnedIds = [],
  priorityIds = [],
  priorityIndices = [],
  includeAmbient = true,
}: GeoLabelArgs): GeoLabelDatum[] {
  const labels: GeoLabelDatum[] = [];
  const emitted = new Set<number>();
  const push = (nodeIndex: number, tier: LabelTier) => {
    if (emitted.has(nodeIndex)) return;
    const radius = scene.nodeMarkRadii[nodeIndex] ?? 0;
    if (radius <= 0) return;
    if (!hasDrawableLabel(scene, nodeIndex)) return;
    emitted.add(nodeIndex);
    const offset = nodeIndex * 3;
    // Bounded here rather than at draw time, so the string the box is measured
    // from is the string the layer renders. Truncating in one and not the
    // other is how a declutter pass silently stops agreeing with what is on
    // screen -- which is also why the box is measured on the very next line
    // rather than anywhere the string could have changed in between.
    const text = geoLabelDisplayText(scene.getNodeLabel(nodeIndex).trim());
    labels.push({
      id: scene.getNodeId(nodeIndex),
      nodeIndex,
      label: text,
      position: [
        scene.nodePositions[offset] ?? 0,
        scene.nodePositions[offset + 1] ?? 0,
        scene.nodePositions[offset + 2] ?? 0,
      ],
      offset: [0, radius + LABEL_NODE_GAP_PX],
      // The collision box includes the opaque plate, not merely the glyphs.
      // Otherwise two backgrounds can overlap even though the text boxes do
      // not, reintroducing the visual smear at dense metro zooms.
      box: geoLabelBoxSize(text),
      rank: { tier, degree: scene.nodeDegree[nodeIndex] ?? 0, radius },
    });
  };

  // Pinned before priority before ambient: ``push`` keeps the first rank a
  // node is offered, so a node that is both selected and a neighbour is
  // pinned rather than merely prioritised.
  //
  // The pinned set is resolved to indices first and then bounded by radius.
  // Bounding it is what keeps the overlap bypass safe; picking the LARGEST is
  // what makes the bound predictable rather than dependent on the order the
  // overlay set happened to arrive in.
  const pinnable: number[] = [];
  for (const id of pinnedIds) {
    const index = scene.getNodeIndexById(id);
    if (index != null) pinnable.push(index);
  }
  const pinned =
    pinnable.length <= GEO_PINNED_LABEL_BUDGET
      ? pinnable
      : selectTopIndices({
          count: pinnable.length,
          limit: GEO_PINNED_LABEL_BUDGET,
          scoreAt: (slot) => scene.nodeDegree[pinnable[slot]!] ?? 0,
        }).map((slot) => pinnable[slot]!);
  for (const index of pinned) push(index, "pinned");

  // Nodes past the budget are not labelled at all. They keep their selection
  // ring, which is what actually communicates "this is in your selection" for
  // a set too large to name; adding them here as ambient candidates would put
  // the unbounded scan straight back.

  for (const id of priorityIds) {
    const index = scene.getNodeIndexById(id);
    if (index != null) push(index, "priority");
  }
  for (const index of priorityIndices) push(index, "priority");

  if (includeAmbient) {
    const ambient = selectTopIndices({
      count: scene.nodeCount,
      limit: GEO_AMBIENT_LABEL_BUDGET,
      eligible: (index) => (scene.nodeMarkRadii[index] ?? 0) > 0,
      // Chosen on connectivity, matching how the survivors are then ranked. A
      // budget picked on drawn size and a filter resolved on degree would
      // fight: the best-connected names could be cut before the filter ever
      // saw them.
      scoreAt: (index) => scene.nodeDegree[index] ?? 0,
      admit: (index) => hasDrawableLabel(scene, index),
    });
    for (const index of ambient) push(index, "ambient");
  }

  // Sorted here, once per scene or selection change, rather than inside the
  // declutter pass which reruns on the camera. The key cannot change with the
  // camera, so re-sorting per zoom frame was re-deriving a fixed order
  // roughly sixty times a second.
  return labels.sort((a, b) => compareLabelRank(a.rank, b.rank));
}

/**
 * The label layer.
 *
 * ``labels`` is expected to have been through ``declutterGeoLabels`` already:
 * this draws exactly what it is given. Overlap resolution is deliberately not
 * done here, because it depends on the camera and this layer must not.
 */
export function createGeoLabelLayer(
  labels: GeoLabelDatum[],
  theme: GeoTheme,
  /** The ground-elevation correction the marks take. A name corrected
   *  differently from the mark it names drifts away from it. */
  modelMatrix?: number[],
) {
  void theme;
  return new TextLayer<GeoLabelDatum>({
    id: GEO_LABEL_LAYER_ID,
    modelMatrix: modelMatrix as never,
    data: labels,
    coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
    getPosition: (label) => label.position,
    getText: (label) => label.label,
    getColor: GEO_LABEL_INK,
    background: true,
    getBackgroundColor: GEO_LABEL_BACKGROUND,
    backgroundPadding: GEO_LABEL_BACKGROUND_PADDING,
    getPixelOffset: (label) => label.offset,
    // The four the declutter pass measures against. Stated rather than
    // inherited: see the constants for why.
    getSize: GEO_LABEL_FONT_SIZE,
    fontFamily: GEO_LABEL_FONT_FAMILY,
    lineHeight: LABEL_LINE_HEIGHT,
    sizeUnits: "pixels",
    characterSet: "auto",
    fontSettings: {
      sdf: true,
      fontSize: 64,
      buffer: 6,
      radius: 10,
      cutoff: 0.25,
    },
    outlineWidth: 0,
    getTextAnchor: "middle",
    getAlignmentBaseline: "top",
    // Labels face the CAMERA, always. Left flat they lie in the ground plane,
    // so the moment the camera pitches a facility name foreshortens into an
    // unreadable sliver and the ones near the horizon vanish entirely. A name
    // is chrome about the map rather than a thing standing on it, so it is
    // screen-space in every camera the pane can adopt.
    billboard: true,
    parameters: GEO_OVERLAY_PARAMETERS,
    pickable: false,
  });
}
