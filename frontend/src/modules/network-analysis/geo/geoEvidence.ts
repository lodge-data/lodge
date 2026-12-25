import { defineText, localizeText } from "@/lib/i18n";
/**
 * Evidence-split relationship arcs.
 *
 * ``edge_evidence_class`` is 0 for a relationship the model inferred with
 * nothing behind it and 1 for one a source document backs. The whole reason
 * the column exists is that an analyst must never mistake a model guess for a
 * sourced dependency, so the two classes are drawn as two separate layers with
 * two different SHAPES.
 *
 * Geometry, not alpha, is the carrier. Alpha is not a legible channel over a
 * basemap: a translucent line over dark water and the same line over a bright
 * city block read as different strengths, and an operator cannot compare them.
 * The shapes are chosen to survive both camera regimes:
 *
 * - Source-backed: ``tilt = 0``, ``height = 0``. A taut straight segment
 *   pinned to the ground. Looks like a direct, factual link from directly
 *   overhead and stays flat on the terrain when the camera is pitched.
 * - Model-inferred: ``tilt = 62``, ``height = 0.55``. The arc plane is rolled
 *   over, so from directly overhead the link visibly BOWS away from the
 *   straight path between its endpoints, and when the camera pitches it also
 *   lifts off the ground. Either way it never resolves to the same figure as a
 *   source-backed link.
 *
 * Tilt is what does the work, not height. An untilted deck.gl arc lies in a
 * vertical plane, so from a top-down camera it projects to a straight line no
 * matter how tall it is: lofting the inferred links and leaving them untilted
 * would have distinguished nothing at all in the default view.
 */

import { ArcLayer } from "@deck.gl/layers";
import { COORDINATE_SYSTEM } from "@deck.gl/core";
import type { GeoTheme } from "./geoBasemap";
import { GEO_LINK_PARAMETERS } from "./geoDepth";
import {
  EVIDENCE_CLASS_MODEL_INFERRED,
  EVIDENCE_CLASS_SOURCE_BACKED,
  type PackedNetworkBinaryGraph,
} from "../network-binary-format";

export const SOURCE_BACKED_ARC_LAYER_ID = "network-geo-arcs-source-backed";
export const MODEL_INFERRED_ARC_LAYER_ID = "network-geo-arcs-model-inferred";
export const UNCLASSIFIED_ARC_LAYER_ID = "network-geo-arcs-unclassified";

export const SOURCE_BACKED_LABEL = defineText("Source-backed");
export const MODEL_INFERRED_LABEL = defineText("Model-inferred");
export const UNCLASSIFIED_LABEL = defineText("Evidence not disclosed");

/**
 * Colour is the secondary channel, and it is pointed the other way from the
 * obvious one.
 *
 * The instinct is to draw the sourced link boldly and let the guess fade out.
 * On a readiness map that is backwards: the sourced dependency is the settled
 * fact an analyst can move past, and the model's guess is the claim they have
 * to go and check. A pale violet at 150 alpha over a basemap made that claim
 * nearly invisible, which is the failure mode where an analyst reads the map
 * as complete.
 *
 * So model-inferred is amber -- the warning hue, the mark with the most
 * contrast against the basemap under either theme, fully opaque -- and
 * source-backed is a calm cyan. Neither relies on a viewer resolving a hue
 * difference: the shapes already say which is which, and amber against cyan is
 * a warm/cool split that survives the common colour-vision deficiencies as a
 * luminance difference.
 */
export interface GeoEvidencePalette {
  sourceBacked: [number, number, number, number];
  modelInferred: [number, number, number, number];
  unclassified: [number, number, number, number];
}

/**
 * Stated for both themes, because "visible" is a claim about the surface
 * underneath. Under a dark map the loud colour is the bright one; under a light
 * map it is the deep one, and carrying the dark theme's pale cyan onto paper
 * would have made the sourced links vanish while looking like a palette
 * somebody chose. Within each theme the warm/cool split and the ordering above
 * hold: the model's guess is the higher-contrast mark against that theme's
 * basemap, and the shapes say which is which regardless of colour.
 */
export const GEO_EVIDENCE_PALETTE: Record<GeoTheme, GeoEvidencePalette> = {
  dark: {
    sourceBacked: [125, 211, 252, 225],
    modelInferred: [251, 176, 52, 255],
    unclassified: [203, 213, 225, 225],
  },
  light: {
    sourceBacked: [2, 132, 199, 235],
    modelInferred: [180, 83, 9, 255],
    unclassified: [71, 85, 105, 225],
  },
};

const SOURCE_BACKED_WIDTH_PX = 2.2;
// Not thinner than a sourced link. A width difference is a third encoding
// nobody asked for, and it was pointing the same wrong way the alpha was.
const MODEL_INFERRED_WIDTH_PX = 2.2;

const MODEL_INFERRED_TILT = 62;
const MODEL_INFERRED_HEIGHT = 0.55;

/** Edge positions for one evidence class, ready for an ``ArcLayer``. */
export interface GeoArcData {
  length: number;
  sourcePositions: Float64Array;
  targetPositions: Float64Array;
  /** Index into the graph's edge arrays, so a picked arc resolves back to a
   *  relationship id. */
  edgeIndices: Int32Array;
}

export interface GeoEvidenceArcs {
  sourceBacked: GeoArcData;
  modelInferred: GeoArcData;
  /** Edges the artifact carries no evidence classification for. Non-empty
   *  only on artifacts where the column was stripped (public embeds). */
  unclassified: GeoArcData;
  /** False when the artifact carries no ``edge_evidence_class`` array at all.
   *  An empty array must never be read as "every edge is model-inferred". */
  evidenceDisclosed: boolean;
}

function allocateArcData(length: number): GeoArcData {
  return {
    length,
    sourcePositions: new Float64Array(length * 3),
    targetPositions: new Float64Array(length * 3),
    edgeIndices: new Int32Array(length),
  };
}

/** Bucket an edge was assigned to, or ``ARC_BUCKET_SKIP`` for one that is not
 *  drawn. Indices into the per-bucket arrays below, so the counting pass and
 *  the filling pass cannot disagree about what goes where. */
const ARC_BUCKET_SKIP = -1;
const ARC_BUCKET_SOURCE_BACKED = 0;
const ARC_BUCKET_MODEL_INFERRED = 1;
const ARC_BUCKET_UNCLASSIFIED = 2;
const ARC_BUCKET_COUNT = 3;

export interface BuildGeoEvidenceArcsArgs {
  graph: PackedNetworkBinaryGraph;
  /** Full-precision lon/lat/alt triples from ``geoNodePositions``. */
  nodePositions: Float64Array;
  /** Edge indices to draw. Omitted means every edge in the artifact. */
  visibleEdges?: Uint8Array;
  /** Draw endpoints on the local ground plane. Used by a mixed-elevation
   * scene: one arc can join sampled and unsampled marks, so it cannot take
   * either mark layer's single elevation matrix truthfully. */
  flattenElevation?: boolean;
}

/**
 * Two passes, no growable arrays.
 *
 * The first pass records which bucket each edge belongs to and how many edges
 * each bucket holds; the second fills arrays allocated at exactly that size.
 * Accumulating into ``number[]`` and copying with ``Float64Array.from`` cost
 * 1.2M pushed doubles plus a full copy at a 200k-edge window, roughly 30 MB of
 * transient garbage every time the scene was rebuilt, for buffers whose final
 * size is known after one cheap integer pass.
 */
export function buildGeoEvidenceArcs({
  graph,
  nodePositions,
  visibleEdges,
  flattenElevation = false,
}: BuildGeoEvidenceArcsArgs): GeoEvidenceArcs {
  const { edgeSourceIndex, edgeTargetIndex, edgeEvidenceClass } = graph.arrays;
  const edgeCount = graph.edgeCount;
  const evidenceDisclosed = edgeEvidenceClass.length >= edgeCount;

  const bucketOf = new Int8Array(edgeCount);
  const counts = new Int32Array(ARC_BUCKET_COUNT);
  for (let index = 0; index < edgeCount; index += 1) {
    if (
      (visibleEdges && visibleEdges[index] === 0) ||
      (edgeSourceIndex[index] ?? -1) < 0 ||
      (edgeTargetIndex[index] ?? -1) < 0
    ) {
      bucketOf[index] = ARC_BUCKET_SKIP;
      continue;
    }
    // An unreadable byte falls to model-inferred, never to source-backed:
    // over-claiming a guess as sourced is the one error this split must not
    // make, and the length check above already makes it unreachable.
    const bucket = !evidenceDisclosed
      ? ARC_BUCKET_UNCLASSIFIED
      : (edgeEvidenceClass[index] ?? EVIDENCE_CLASS_MODEL_INFERRED) ===
          EVIDENCE_CLASS_SOURCE_BACKED
        ? ARC_BUCKET_SOURCE_BACKED
        : ARC_BUCKET_MODEL_INFERRED;
    bucketOf[index] = bucket;
    counts[bucket] += 1;
  }

  const buckets = [
    allocateArcData(counts[ARC_BUCKET_SOURCE_BACKED]),
    allocateArcData(counts[ARC_BUCKET_MODEL_INFERRED]),
    allocateArcData(counts[ARC_BUCKET_UNCLASSIFIED]),
  ];
  const filled = new Int32Array(ARC_BUCKET_COUNT);
  for (let index = 0; index < edgeCount; index += 1) {
    const bucket = bucketOf[index];
    if (bucket === ARC_BUCKET_SKIP) continue;
    const data = buckets[bucket];
    const at = filled[bucket];
    filled[bucket] = at + 1;
    const writeOffset = at * 3;
    const sourceOffset = (edgeSourceIndex[index] ?? 0) * 3;
    const targetOffset = (edgeTargetIndex[index] ?? 0) * 3;
    data.sourcePositions[writeOffset] = nodePositions[sourceOffset] ?? 0;
    data.sourcePositions[writeOffset + 1] =
      nodePositions[sourceOffset + 1] ?? 0;
    // The endpoint's ground elevation, carried so a link stays attached to the
    // marks it joins. Left at zero it would lie on deck's scene plane while
    // the facilities at both ends stood on the terrain, and a supply route
    // running under the sites it connects reads as a rendering fault.
    data.sourcePositions[writeOffset + 2] = flattenElevation
      ? 0
      : (nodePositions[sourceOffset + 2] ?? 0);
    data.targetPositions[writeOffset] = nodePositions[targetOffset] ?? 0;
    data.targetPositions[writeOffset + 1] =
      nodePositions[targetOffset + 1] ?? 0;
    data.targetPositions[writeOffset + 2] = flattenElevation
      ? 0
      : (nodePositions[targetOffset + 2] ?? 0);
    data.edgeIndices[at] = index;
  }

  return {
    sourceBacked: buckets[ARC_BUCKET_SOURCE_BACKED],
    modelInferred: buckets[ARC_BUCKET_MODEL_INFERRED],
    unclassified: buckets[ARC_BUCKET_UNCLASSIFIED],
    evidenceDisclosed,
  };
}

interface ArcLayerBinaryData {
  length: number;
  attributes: Record<string, { value: Float64Array; size: number }>;
}

function arcBinaryData(data: GeoArcData): ArcLayerBinaryData {
  return {
    length: data.length,
    attributes: {
      // Float64Array on an fp64 attribute: deck.gl splits it into the
      // high/low pair itself, which is what keeps a facility on its own
      // building instead of the one next door.
      getSourcePosition: { value: data.sourcePositions, size: 3 },
      getTargetPosition: { value: data.targetPositions, size: 3 },
    },
  };
}

/** A hovered arc, resolved back to the graph's edge index and the pointer it
 *  was picked under, so the caller can place a readout next to it. */
export interface GeoArcHover {
  edgeIndex: number;
  x: number;
  y: number;
}

export type GeoArcHoverHandler = (hover: GeoArcHover | null) => void;

interface GeoArcLayerOptions {
  id: string;
  data: GeoArcData;
  color: [number, number, number, number];
  widthPx: number;
  tilt: number;
  height: number;
  onHover?: GeoArcHoverHandler;
  modelMatrix?: number[];
}

function createGeoArcLayer({
  id,
  data,
  color,
  widthPx,
  tilt,
  height,
  onHover,
  modelMatrix,
}: GeoArcLayerOptions) {
  return new ArcLayer({
    id,
    modelMatrix: modelMatrix as never,
    data: arcBinaryData(data) as never,
    coordinateSystem: COORDINATE_SYSTEM.LNGLAT,
    getSourceColor: color,
    getTargetColor: color,
    getWidth: widthPx,
    widthUnits: "pixels",
    getTilt: tilt,
    getHeight: height,
    // A straight link needs no tessellation; a bowed one does, or the bow
    // reads as a chain of chords.
    numSegments: height === 0 && tilt === 0 ? 2 : 50,
    // A flat link lies exactly ON the ground plane the basemap writes depth
    // into, so under pitch it z-fights the tiles it crosses and stipples in
    // and out along its length. See ``geoDepth``.
    parameters: GEO_LINK_PARAMETERS,
    pickable: Boolean(onHover),
    onHover: onHover
      ? (info) => {
          const edgeIndex =
            info.index >= 0 ? (data.edgeIndices[info.index] ?? null) : null;
          onHover(
            edgeIndex === null ? null : { edgeIndex, x: info.x, y: info.y },
          );
        }
      : undefined,
  });
}

export interface GeoEvidenceLayerOptions {
  arcs: GeoEvidenceArcs;
  /** Which theme's palette the arcs are drawn in. */
  theme: GeoTheme;
  /** Fires with the hovered relationship, so the pane can say what the link
   *  is and which evidence class it belongs to. Omitting it leaves the arcs
   *  unpickable, which also makes ``edgeIndices`` unused. */
  onHoverEdge?: GeoArcHoverHandler;
  /** The ground-elevation correction the marks take. The arcs take the SAME
   *  one: the endpoints are the marks, and a link corrected differently from
   *  the facilities it joins detaches from both. */
  modelMatrix?: number[];
}

/** The arc layers, back to front: inferred first so a source-backed link is
 *  never buried under a guess. */
export function createGeoEvidenceLayers({
  arcs,
  theme,
  onHoverEdge,
  modelMatrix,
}: GeoEvidenceLayerOptions) {
  const palette = GEO_EVIDENCE_PALETTE[theme];
  const layers = [];
  if (arcs.modelInferred.length > 0) {
    layers.push(
      createGeoArcLayer({
        id: MODEL_INFERRED_ARC_LAYER_ID,
        modelMatrix,
        data: arcs.modelInferred,
        color: palette.modelInferred,
        widthPx: MODEL_INFERRED_WIDTH_PX,
        tilt: MODEL_INFERRED_TILT,
        height: MODEL_INFERRED_HEIGHT,
        onHover: onHoverEdge,
      }),
    );
  }
  if (arcs.sourceBacked.length > 0) {
    layers.push(
      createGeoArcLayer({
        id: SOURCE_BACKED_ARC_LAYER_ID,
        modelMatrix,
        data: arcs.sourceBacked,
        color: palette.sourceBacked,
        widthPx: SOURCE_BACKED_WIDTH_PX,
        tilt: 0,
        height: 0,
        onHover: onHoverEdge,
      }),
    );
  }
  if (arcs.unclassified.length > 0) {
    layers.push(
      createGeoArcLayer({
        id: UNCLASSIFIED_ARC_LAYER_ID,
        modelMatrix,
        data: arcs.unclassified,
        color: palette.unclassified,
        widthPx: SOURCE_BACKED_WIDTH_PX,
        tilt: 0,
        height: 0,
        onHover: onHoverEdge,
      }),
    );
  }
  return layers;
}

export interface GeoEvidenceLegendEntry {
  id: string;
  label: string;
  color: [number, number, number, number];
  /** How the shape reads, so the legend teaches the encoding rather than
   *  only naming a colour. */
  shapeLabel: string;
  count: number;
}

export function geoEvidenceLegend(
  arcs: GeoEvidenceArcs,
  theme: GeoTheme,
): GeoEvidenceLegendEntry[] {
  const palette = GEO_EVIDENCE_PALETTE[theme];
  if (!arcs.evidenceDisclosed) {
    return [
      {
        id: "unclassified",
        label: localizeText(UNCLASSIFIED_LABEL),
        color: palette.unclassified,
        shapeLabel: localizeText(defineText("Straight link")),
        count: arcs.unclassified.length,
      },
    ];
  }
  return [
    {
      id: "source_backed",
      label: localizeText(SOURCE_BACKED_LABEL),
      color: palette.sourceBacked,
      shapeLabel: localizeText(defineText("Straight link")),
      count: arcs.sourceBacked.length,
    },
    {
      id: "model_inferred",
      label: localizeText(MODEL_INFERRED_LABEL),
      color: palette.modelInferred,
      shapeLabel: localizeText(defineText("Bowed arc")),
      count: arcs.modelInferred.length,
    },
  ];
}
