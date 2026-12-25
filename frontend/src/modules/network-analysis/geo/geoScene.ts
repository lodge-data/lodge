/**
 * Render buffers for the geographic pane, built from the packed lnglat
 * artifact.
 *
 * A sibling of ``buildPackedBinaryGpuScene``, not a parameterization of it.
 * The relational builder recentres and scales positions about the layout's
 * centroid, which is meaningful for a force layout and destructive for
 * coordinates: a facility's longitude is where it is, and there is no spacing
 * knob that may move it. It also packs positions as float32, which quantizes a
 * longitude to roughly a metre. Keeping the two builders separate is what
 * stops a future spacing tweak from silently sliding a map.
 *
 * Node radii here are PIXELS, not world units. A facility has no size in
 * degrees, and a world-sized disc would grow to cover a county as the operator
 * zooms out, which is a claim about area that the data does not make.
 */

import type {
  PackedNetworkBinaryGraph,
  UnsignedMetricArray,
} from "../network-binary-format";
import {
  packedNodeSizeSource,
  scaledNodeVisualValue,
} from "../network-visual-metrics";
import {
  colorToBuffer,
  DIM_NODE_RIM_COLOR,
  NODE_RIM_COLOR,
  NODE_RIM_WIDTH_PX,
} from "@lodge-labs/gpu-graph";
import { outsideValidWindow } from "../graph-types";
import {
  buildNodeColorSource,
  numericPropertyColor,
  type NodeColorSource,
  type Rgba,
} from "../nodeColorSource";
import type { ObjectStateColors } from "./geoObjectStateColors";
import { dwellRim, GEO_STATELESS_COLOR } from "./geoObjectStateColors";
import {
  COLOR_SELECTION_ENTITY_TYPE,
  DEFAULT_SIZE_METRIC,
  type ColorSelection,
  type SizeMetric,
} from "../types";
import type { GeoTrackPosition } from "./geoTracks";
import { geoNodePositions } from "./geoCoordinates";
import { splitGeoElevation } from "./geoElevation";

/** Screen radius envelope for a placed node. The floor keeps a lone facility
 *  clickable at continental zoom; the ceiling stops a hub from swallowing the
 *  metro it sits in. */
export const GEO_NODE_RADIUS_MIN_PX = 3;
export const GEO_NODE_RADIUS_MAX_PX = 16;

/**
 * deck.gl's binary-attribute form. Held on the scene rather than rebuilt at
 * layer-construction time: deck.gl compares ``data`` BY REFERENCE, so a fresh
 * object literal wrapping the very same typed arrays reads as a data change
 * and re-uploads every attribute. At 200k nodes that is ~6.4 MB back to the
 * GPU for a wrapper that changed nothing.
 */
export interface GeoNodeBinaryData {
  length: number;
  attributes: Record<
    string,
    { value: Float64Array | Float32Array | Uint8ClampedArray; size: number }
  >;
}

export interface GeoScene {
  nodeCount: number;
  /** Lon/lat/alt triples at full float64 precision. */
  /** Lon/lat/elevation triples. The third component is ABSOLUTE ground
   *  elevation in metres, 0 where unknown; see ``geoElevation``. */
  nodePositions: Float64Array;
  /** Per node: 1 where the artifact carried a ground elevation. The marks that
   *  have one are drawn with the scene-plane correction and the ones that do
   *  not are drawn without it, because one layer has one matrix. */
  nodeElevationKnown: Uint8Array;
  /** How many of each, so a caller can skip the split entirely in the two
   *  common cases: every mark known, or none. */
  elevationKnownCount: number;
  /** PRESENCE. Zero means the filters hid this node: it is not on the map at
   *  all, has no colour, no edges, and does not count. Every "is it here"
   *  question reads this one. */
  nodeRadii: Float32Array;
  /** DRAWN AS ITS OWN DOT. Equal to ``nodeRadii`` except zero where
   *  something else already speaks for the node -- a region fill it is the
   *  entity of, a cluster bubble it is grouped into. The node is still
   *  present: it still counts, still anchors its region, still clusters. Only
   *  the disc, its label and its icon step aside. Every "should I draw a dot"
   *  question reads this one. */
  nodeMarkRadii: Float32Array;
  /** Connection count per node, straight off the packed artifact.
   *
   *  Kept separate from ``nodeRadii`` because radius follows whichever metric
   *  the graph is SIZED by, which the operator chooses and which may be
   *  pagerank or mention count or nothing structural at all. Label priority
   *  ranks on connectivity regardless, so a hub keeps its name however the
   *  view happens to be sized. */
  nodeDegree: UnsignedMetricArray;
  nodeFillColors: Uint8ClampedArray;
  nodeLineColors: Uint8ClampedArray;
  nodeLineWidths: Float32Array;
  /** The buffers above in deck.gl's binary form, allocated once with them. */
  nodeAttributes: GeoNodeBinaryData;
  /** 1 where the edge should be drawn. Consumed by the evidence split. */
  visibleEdges: Uint8Array;
  getNodeId: (index: number) => string;
  getNodeIndexById: (id: string) => number | undefined;
  getNodeLabel: (index: number) => string;
  getNodeEntityType: (index: number) => string;
}

/** Neighbour names drawn when a selection is focused. A hub with 4,000
 *  dependencies would otherwise bury its own neighbourhood in text. */
export const GEO_FOCUS_LABEL_BUDGET = 24;

/**
 * Whether the pane is actually drawing this node.
 *
 * A filtered node keeps its slot and is drawn at radius zero, so the buffers
 * stay index-aligned with the packed artifact. That makes "radius above zero"
 * the visibility rule -- and it is stated here, once, because every aggregate
 * built off the scene has to agree with it. A cluster count or a density
 * surface that used its own spelling of the rule would disagree with the
 * filter panel above it, silently, in the direction of over-reporting.
 */
/** The fill a node is drawn with, as RGBA. */
export function nodeFillAt(
  scene: Pick<GeoScene, "nodeFillColors">,
  index: number,
): Rgba {
  const offset = index * 4;
  const colors = scene.nodeFillColors;
  return [
    colors[offset] ?? 0,
    colors[offset + 1] ?? 0,
    colors[offset + 2] ?? 0,
    colors[offset + 3] ?? 255,
  ];
}

export function isNodePlaced(scene: GeoScene, index: number): boolean {
  return (scene.nodeRadii[index] ?? 0) > 0;
}

/** The scene indices the pane is drawing, in order. */
export function placedNodeIndices(scene: GeoScene): number[] {
  const indices: number[] = [];
  for (let index = 0; index < scene.nodeCount; index += 1) {
    if (isNodePlaced(scene, index)) indices.push(index);
  }
  return indices;
}

/**
 * The neighbourhood of a selection: the edges incident to it, the nodes at
 * both ends of those edges, and the neighbour ids worth naming.
 *
 * Derived from the SELECTION, never folded into the scene. ``buildGeoScene``
 * stays selection-blind so a click cannot re-allocate every node buffer; this
 * allocates two byte masks and walks the edge list once, and the layers read
 * the masks to decide what recedes.
 */
export interface GeoEmphasis {
  /** 1 where the edge is incident to a selected node. */
  focusEdges: Uint8Array;
  /** 1 where the node is selected or sits at the far end of a focused edge. */
  focusNodes: Uint8Array;
  focusNodeCount: number;
  focusEdgeCount: number;
  /** Neighbours, capped, for the label layer. Excludes the selection itself,
   *  which the caller already labels. */
  neighbourIds: string[];
}

export interface BuildGeoEmphasisArgs {
  graph: PackedNetworkBinaryGraph;
  scene: GeoScene;
  /** Selected and highlighted ids. A region select returns many, so this is a
   *  set operation in every case, not a single-node special case. */
  selectedIds: readonly string[];
  /** The edges the pane is drawing. An edge the filters excluded is not part
   *  of anyone's neighbourhood. */
  visibleEdges: Uint8Array;
  neighbourLabelLimit?: number;
}

export function buildGeoEmphasis({
  graph,
  scene,
  selectedIds,
  visibleEdges,
  neighbourLabelLimit = GEO_FOCUS_LABEL_BUDGET,
}: BuildGeoEmphasisArgs): GeoEmphasis | null {
  const nodeCount = scene.nodeCount;
  const focusNodes = new Uint8Array(nodeCount);
  let selectedCount = 0;
  for (const id of selectedIds) {
    const index = scene.getNodeIndexById(id);
    if (index == null || index < 0 || index >= nodeCount) continue;
    // A node the filters hid is not on the map, so focusing it would dim the
    // whole scene in favour of nothing.
    if ((scene.nodeRadii[index] ?? 0) <= 0) continue;
    if (focusNodes[index] === 0) selectedCount += 1;
    focusNodes[index] = 1;
  }
  if (selectedCount === 0) return null;

  const { edgeSourceIndex, edgeTargetIndex } = graph.arrays;
  const focusEdges = new Uint8Array(graph.edgeCount);
  const neighbours: number[] = [];
  let focusEdgeCount = 0;
  for (let index = 0; index < graph.edgeCount; index += 1) {
    if (visibleEdges[index] !== 1) continue;
    const source = edgeSourceIndex[index] ?? -1;
    const target = edgeTargetIndex[index] ?? -1;
    if (source < 0 || target < 0) continue;
    if (focusNodes[source] !== 1 && focusNodes[target] !== 1) continue;
    focusEdges[index] = 1;
    focusEdgeCount += 1;
    // 2 marks a neighbour: it is drawn at full strength like the selection,
    // and it is what the label budget spends itself on.
    if (focusNodes[source] === 0) {
      focusNodes[source] = 2;
      neighbours.push(source);
    }
    if (focusNodes[target] === 0) {
      focusNodes[target] = 2;
      neighbours.push(target);
    }
  }

  // Biggest neighbours first: with a budget below the degree, the names an
  // analyst gets should be the ones the pane already draws largest.
  neighbours.sort(
    (left, right) =>
      (scene.nodeRadii[right] ?? 0) - (scene.nodeRadii[left] ?? 0),
  );
  const neighbourIds = neighbours
    .slice(0, Math.max(0, neighbourLabelLimit))
    .map((index) => scene.getNodeId(index));

  return {
    focusEdges,
    focusNodes,
    focusNodeCount: selectedCount + neighbours.length,
    focusEdgeCount,
    neighbourIds,
  };
}

/**
 * A subset of the scene's nodes in deck.gl's binary form, copied out of the
 * scene's own buffers in the order the indices are given.
 *
 * Sized to the subset, not to the window: the scene buffers are never touched,
 * so an overlay costs a few hundred bytes instead of re-uploading every node.
 * Shared by the focus overlay and by the unclustered points of the cluster
 * mode, which are the same operation over a different index set -- and which,
 * written twice, would be two places for the colour or the rim width of a dot
 * to stop agreeing with the dot the points mode draws for the same entity.
 */
export function geoNodeDataForIndices(
  scene: GeoScene,
  indices: ArrayLike<number>,
  /** Which radius a copied node takes. ``mark`` is the dot the points mode
   *  draws (zero where a bubble or a region fill speaks for the node);
   *  ``presence`` is the node's own size regardless, for the one drawer that
   *  IS the thing speaking for it: a cluster frame handing back a member that
   *  stands alone at this zoom. */
  radiusSource: "mark" | "presence" = "mark",
): GeoNodeBinaryData {
  const length = indices.length;
  const positions = new Float64Array(length * 3);
  const radii = new Float32Array(length);
  const fillColors = new Uint8ClampedArray(length * 4);
  const lineColors = new Uint8ClampedArray(length * 4);
  const lineWidths = new Float32Array(length);
  for (let at = 0; at < length; at += 1) {
    const index = indices[at] ?? 0;
    const from = index * 3;
    const to = at * 3;
    positions[to] = scene.nodePositions[from] ?? 0;
    positions[to + 1] = scene.nodePositions[from + 1] ?? 0;
    positions[to + 2] = scene.nodePositions[from + 2] ?? 0;
    radii[at] =
      (radiusSource === "presence" ? scene.nodeRadii[index] : scene.nodeMarkRadii[index]) ?? 0;
    const fromColor = index * 4;
    const toColor = at * 4;
    for (let channel = 0; channel < 4; channel += 1) {
      fillColors[toColor + channel] =
        scene.nodeFillColors[fromColor + channel] ?? 0;
      lineColors[toColor + channel] =
        scene.nodeLineColors[fromColor + channel] ?? 0;
    }
    lineWidths[at] = scene.nodeLineWidths[index] ?? 0;
  }
  return {
    length,
    attributes: {
      getPosition: { value: positions, size: 3 },
      getRadius: { value: radii, size: 1 },
      getFillColor: { value: fillColors, size: 4 },
      getLineColor: { value: lineColors, size: 4 },
      getLineWidth: { value: lineWidths, size: 1 },
    },
  };
}

/** The focused nodes in deck.gl's binary form. The mask is resolved to indices
 *  once and then copied by ``geoNodeDataForIndices``. */
export function buildGeoFocusNodeData(
  scene: GeoScene,
  focusNodes: Uint8Array,
  /** Indices drawn as a glyph rather than a disc. They are EXCLUDED rather
   *  than drawn at radius zero: this layer is a compacted subset, so leaving
   *  them in would carry a zero-radius vertex per glyph for nothing. Without
   *  this the focus layer redrew the original disc over the icon, and clicking
   *  a facility turned its glyph back into a dot. */
  suppressed?: ReadonlySet<number>,
  elevationKnown?: boolean,
): GeoNodeBinaryData {
  const indices: number[] = [];
  for (let index = 0; index < scene.nodeCount; index += 1) {
    if (focusNodes[index] === 0) continue;
    if (suppressed?.has(index)) continue;
    if (
      elevationKnown !== undefined &&
      (scene.nodeElevationKnown[index] === 1) !== elevationKnown
    ) {
      continue;
    }
    indices.push(index);
  }
  return geoNodeDataForIndices(scene, indices);
}

/** One elevation half of a binary node layer. Only radius and stroke width
 * are copied; positions and colours stay shared with the scene. */
export function geoNodeDataForElevation(
  scene: GeoScene,
  source: GeoNodeBinaryData,
  known: boolean,
): GeoNodeBinaryData {
  const sourceRadii = source.attributes.getRadius?.value as Float32Array;
  const sourceWidths = source.attributes.getLineWidth?.value as Float32Array;
  const radii = Float32Array.from(sourceRadii);
  const lineWidths = Float32Array.from(sourceWidths);
  for (let index = 0; index < scene.nodeCount; index += 1) {
    if ((scene.nodeElevationKnown[index] === 1) !== known) {
      radii[index] = 0;
      lineWidths[index] = 0;
    }
  }
  return {
    length: source.length,
    attributes: {
      ...source.attributes,
      getRadius: { value: radii, size: 1 },
      getLineWidth: { value: lineWidths, size: 1 },
    },
  };
}

/** Suppress placed positions currently owned by a trajectory marker.
 *
 * A moving operational object can also have a stored home/current placement.
 * Drawing both makes one person or vehicle appear to exist in two places. The
 * trajectory is the time-specific position, so it wins while it supplies a
 * mark. Keep the binary arrays aligned and zero only the two drawable sizes,
 * matching the icon suppression contract above this layer family. */
export function geoNodeDataSuppressingEntityIds(
  scene: GeoScene,
  source: GeoNodeBinaryData,
  entityIds: ReadonlySet<string>,
): GeoNodeBinaryData {
  if (entityIds.size === 0) return source;
  const sourceRadii = source.attributes.getRadius?.value as Float32Array;
  const sourceWidths = source.attributes.getLineWidth?.value as Float32Array;
  const radii = Float32Array.from(sourceRadii);
  const lineWidths = Float32Array.from(sourceWidths);
  for (const entityId of entityIds) {
    const index = scene.getNodeIndexById(entityId);
    if (index === undefined) continue;
    radii[index] = 0;
    lineWidths[index] = 0;
  }
  return {
    length: source.length,
    attributes: {
      ...source.attributes,
      getRadius: { value: radii, size: 1 },
      getLineWidth: { value: lineWidths, size: 1 },
    },
  };
}

export interface BuildGeoSceneArgs {
  graph: PackedNetworkBinaryGraph;
  entityTypeColors?: ReadonlyMap<string, string>;
  hiddenIds?: ReadonlySet<string>;
  /** Nodes that stay PRESENT but are not drawn as their own dot, because
   *  something else on the map already stands for them. Distinct from
   *  ``hiddenIds`` on purpose: hiding removes a node from counts, regions and
   *  clustering, which is exactly wrong for the country a choropleth is
   *  colouring or the point a bubble is grouping. */
  markSuppressedIds?: ReadonlySet<string>;
  /** The same suppression by TYPE, for a rule that names types rather than
   *  ids: shaped types whose shapes are not on the map yet. Evaluated once per
   *  type, not per node. */
  markSuppressedTypes?: (entityType: string) => boolean;
  /** Entity types kept at full strength; everything else recedes. */
  spotlightKeys?: ReadonlySet<string>;
  minMentionCount?: number;
  sizeMetric?: SizeMetric;
  /** What the nodes are coloured by. A property selection is resolved against
   *  the artifact's packed value table; an artifact that does not carry the
   *  chosen property falls back to entity type rather than colouring every
   *  node as unset. */
  colorSelection?: ColorSelection;
  /** Operational state for the drawn nodes, from the sidecar.
   *
   *  Handed to the scene rather than resolved inside it, because state is not
   *  in the artifact and never will be: it moves on operational tempo while
   *  the artifact is cached by viewport. Absent -- for the whole scene or for
   *  one node -- is not an error. An entity with no state keeps its type
   *  colour and an ordinary rim, which is what "nothing has happened to this
   *  yet" should look like. */
  objectStates?: GeoObjectStateInput;
  /** Values of the coloured property read AT THE PLAYHEAD, by node id, for the
   *  nodes that carry it as a time series. Present keys override the packed
   *  (latest) value; a ``null`` means the entity had no reading then and
   *  takes the no-value colour. Absent keys keep the packed colour. */
  colorValueOverrides?: ReadonlyMap<string, number | null>;
  /** Server elevations with any missing values filled from the terrain tiles
   *  currently under the map. This remains a sidecar because terrain tiles
   *  arrive independently of the packed graph artifact. */
  nodeElevations?: Float32Array;
  /** The replay instant the scene answers for, against the artifact's packed
   *  edge valid-time. A node whose every timed relationship excludes the
   *  instant was not part of the picture then -- a 2020 roster drawn under a
   *  2024 playhead is a false map -- so it is hidden, exactly as a filtered
   *  node is. Nodes with no timed relationship make no temporal claim and
   *  stay. Null asks the all-time question and filters nothing. */
  asOfEpochSeconds?: number | null;
  /** Where the location history puts an entity at the instant, by entity id.
   *  Written over its stored placement, so the scene is the world at that
   *  time and every reading of it (dots, bubbles, density, region counts)
   *  agrees; nothing is drawn twice or in a second colour. */
  positionOverrides?: ReadonlyMap<string, GeoTrackPosition> | null;
}

/** Whether two override maps place every entity at the same lon/lat, so a
 *  playhead tick that moved nobody does not rebuild the scene. */
export function samePositionOverrides(
  a: ReadonlyMap<string, GeoTrackPosition>,
  b: ReadonlyMap<string, GeoTrackPosition>,
): boolean {
  if (a === b) return true;
  if (a.size !== b.size) return false;
  for (const [id, position] of a) {
    const other = b.get(id);
    if (!other || other[0] !== position[0] || other[1] !== position[1])
      return false;
  }
  return true;
}

/** Whether two id sets name the same entities. */
export function sameIdSet(
  a: ReadonlySet<string>,
  b: ReadonlySet<string>,
): boolean {
  return a === b || (a.size === b.size && [...a].every((id) => b.has(id)));
}

export interface GeoObjectStateInput {
  states: Readonly<
    Record<string, { state: string; entity_type: string; dwell_band: string }>
  >;
  colors: ObjectStateColors;
}

function geoNodeRadiusPx(value: number, maxValue: number): number {
  const scaled = Math.sqrt(scaledNodeVisualValue(value, maxValue));
  const normalized = Math.min(1, Math.max(0, (scaled - Math.sqrt(2)) / 3.3));
  return (
    GEO_NODE_RADIUS_MIN_PX +
    normalized * (GEO_NODE_RADIUS_MAX_PX - GEO_NODE_RADIUS_MIN_PX)
  );
}

/**
 * The scene deliberately knows nothing about selection.
 *
 * Selection is drawn by the focus pass as a dimming of everything outside
 * at most a handful of rings. Folding the selected node's colour in here would
 * make a click re-run both loops and re-allocate every buffer -- ~8 MB at a
 * 200k-node window, and the evidence partition downstream with it -- to change
 * four bytes.
 */
export function buildGeoScene({
  graph,
  entityTypeColors,
  hiddenIds,
  markSuppressedIds,
  markSuppressedTypes,
  spotlightKeys,
  minMentionCount = 1,
  sizeMetric = DEFAULT_SIZE_METRIC,
  colorSelection = COLOR_SELECTION_ENTITY_TYPE,
  objectStates,
  colorValueOverrides,
  nodeElevations = graph.arrays.nodeZ,
  asOfEpochSeconds = null,
  positionOverrides = null,
}: BuildGeoSceneArgs): GeoScene {
  const arrays = graph.arrays;
  const packedColorSource = buildNodeColorSource(graph, colorSelection, entityTypeColors);
  const packedNumeric =
    packedColorSource.packed && packedColorSource.packed.kind === "numeric"
      ? packedColorSource.packed
      : null;
  const colorSource: NodeColorSource =
    colorValueOverrides && colorValueOverrides.size > 0 && packedNumeric
      ? {
          ...packedColorSource,
          colorAt: (index) => {
            const id = graph.nodeIdAt(index);
            return colorValueOverrides.has(id)
              ? numericPropertyColor(packedNumeric, colorValueOverrides.get(id))
              : packedColorSource.colorAt(index);
          },
        }
      : packedColorSource;
  const byState = colorSelection.kind === "object_state";
  const nodeCount = graph.nodeCount;
  const sizeSource = packedNodeSizeSource(graph, sizeMetric);
  const maxMetric = sizeSource.max;
  const sizeValues = sizeSource.values;
  const uniformRadius = geoNodeRadiusPx(sizeSource.uniformValue, maxMetric);

  const hasHiddenNodes = (hiddenIds?.size ?? 0) > 0;
  const mentionFloor = Math.max(1, Math.floor(minMentionCount || 1));
  const hasMentionFilter = mentionFloor > 1;
  const hasSpotlight = !!spotlightKeys && spotlightKeys.size > 0;

  const nodePositions = geoNodePositions(graph, nodeElevations);
  const elevationSplit = splitGeoElevation(nodeElevations, nodeCount);
  if (positionOverrides) {
    for (const [entityId, position] of positionOverrides) {
      const index = graph.nodeIndexOf(entityId);
      if (index === undefined) continue;
      nodePositions[index * 3] = position[0];
      nodePositions[index * 3 + 1] = position[1];
      // The history samples its own ground at its coordinate; the stored
      // placement's height would float or bury a dot 50 km from home.
      const elevation = position[2];
      if (elevation !== undefined && Number.isFinite(elevation)) {
        nodePositions[index * 3 + 2] = elevation;
        if (elevationSplit.known[index] !== 1) {
          elevationSplit.known[index] = 1;
          elevationSplit.knownCount += 1;
        }
      }
    }
  }
  const nodeRadii = new Float32Array(nodeCount);
  const nodeMarkRadii = new Float32Array(nodeCount);
  const suppressedTypeCodes = markSuppressedTypes
    ? graph.entityTypes.map((entityType) => markSuppressedTypes(entityType))
    : null;
  const nodeFillColors = new Uint8ClampedArray(nodeCount * 4);
  const nodeLineColors = new Uint8ClampedArray(nodeCount * 4);
  const nodeLineWidths = new Float32Array(nodeCount);
  const nodeHidden = new Uint8Array(nodeCount);

  // An entity's OWN window, when it declares one, is the direct statement and
  // outranks anything inferred from its relationships: a weather alert with an
  // expiry is gone when it expires even if a timeless edge still points at it,
  // and it is present while it holds even if every edge has lapsed. Entities
  // with no window of their own fall through to the edge derivation below,
  // which is the only answer available for them.
  const nodeValidFrom = arrays.nodeValidFrom;
  const nodeValidTo = arrays.nodeValidTo;
  const hasNodeWindows = nodeValidFrom.length > 0 && nodeValidTo.length > 0;

  // One pass over the timed edges answers both temporal questions: which
  // nodes carry ANY valid-time claim, and which of those have at least one
  // relationship valid at the instant. A node with claims and no valid one
  // is hidden below; its edges follow through the endpoint rule, and the
  // stale edge between two otherwise-visible nodes is dropped in the edge
  // pass with the same predicate.
  let nodeTimeClaimed: Uint8Array | null = null;
  let nodeValidAtInstant: Uint8Array | null = null;
  if (asOfEpochSeconds !== null) {
    const validFrom = arrays.edgeValidFrom;
    const validTo = arrays.edgeValidTo;
    for (let index = 0; index < validFrom.length; index += 1) {
      const from = validFrom[index] ?? NaN;
      const to = validTo[index] ?? NaN;
      if (Number.isNaN(from) && Number.isNaN(to)) continue;
      const sourceIndex = arrays.edgeSourceIndex[index] ?? -1;
      const targetIndex = arrays.edgeTargetIndex[index] ?? -1;
      if (sourceIndex < 0 || targetIndex < 0) continue;
      nodeTimeClaimed ??= new Uint8Array(nodeCount);
      nodeValidAtInstant ??= new Uint8Array(nodeCount);
      nodeTimeClaimed[sourceIndex] = 1;
      nodeTimeClaimed[targetIndex] = 1;
      if (!outsideValidWindow(from, to, asOfEpochSeconds)) {
        nodeValidAtInstant[sourceIndex] = 1;
        nodeValidAtInstant[targetIndex] = 1;
      }
    }
  }

  const hiddenByTime = (index: number): boolean => {
    if (asOfEpochSeconds === null) return false;
    if (hasNodeWindows) {
      const from = nodeValidFrom[index] ?? NaN;
      const to = nodeValidTo[index] ?? NaN;
      if (!Number.isNaN(from) || !Number.isNaN(to)) {
        return outsideValidWindow(from, to, asOfEpochSeconds);
      }
    }
    return (
      nodeTimeClaimed !== null &&
      nodeTimeClaimed[index] === 1 &&
      nodeValidAtInstant?.[index] !== 1
    );
  };

  for (let index = 0; index < nodeCount; index += 1) {
    const hidden =
      (hasHiddenNodes
        ? (hiddenIds?.has(graph.nodeIdAt(index)) ?? false)
        : false) ||
      (hasMentionFilter
        ? (arrays.nodeMentionCount[index] ?? 0) < mentionFloor
        : false) ||
      hiddenByTime(index);
    nodeHidden[index] = hidden ? 1 : 0;

    const entityTypeCode = arrays.nodeEntityTypeCode[index] ?? 0;
    const dim =
      hasSpotlight &&
      !spotlightKeys?.has(graph.entityTypes[entityTypeCode] ?? "entity");
    // Resolved per node only when the pane is actually colouring by state, so
    // a type-coloured map pays nothing for the lookup -- ``nodeIdAt`` decodes
    // a string, which at a full window is the difference between a scene build
    // and a scene build plus 200k allocations.
    const stateRow =
      byState && objectStates
        ? objectStates.states[graph.nodeIdAt(index)]
        : undefined;
    const stateFill = stateRow
      ? objectStates?.colors.colorFor(stateRow.entity_type, stateRow.state)
      : null;
    // State mode must visibly be State mode. Retaining the type colour for an
    // entity with no state made a sparse lifecycle project look exactly like
    // Type mode. Neutral is an explicit absence, keyed in the legend.
    const baseFill = byState
      ? (stateFill ?? GEO_STATELESS_COLOR)
      : colorSource.colorAt(index);

    nodeRadii[index] = hidden
      ? 0
      : (sizeValues
        ? geoNodeRadiusPx(sizeValues[index] ?? 0, maxMetric)
        : uniformRadius);
    nodeMarkRadii[index] =
      hidden ||
      (suppressedTypeCodes?.[entityTypeCode] ?? false) ||
      (markSuppressedIds?.has(graph.nodeIdAt(index)) ?? false)
        ? 0
        : nodeRadii[index];
    const colorOffset = index * 4;
    if (hidden) {
      colorToBuffer(nodeFillColors, colorOffset, [0, 0, 0, 0]);
    } else {
      nodeFillColors[colorOffset] = baseFill[0];
      nodeFillColors[colorOffset + 1] = baseFill[1];
      nodeFillColors[colorOffset + 2] = baseFill[2];
      nodeFillColors[colorOffset + 3] = dim
        ? Math.round(baseFill[3] * 0.15)
        : baseFill[3];
    }
    if (!hidden) {
      // A rim separates a dot from the basemap underneath it as much as from
      // its neighbours: an unrimmed coloured disc over a city block is very
      // hard to find.
      // Dwell rides the RIM, not the fill: the fill already answers "what
      // state", and a colour answering two questions answers neither. A dimmed
      // node keeps the dim rim -- it is receding from attention, so warming it
      // for dwell would fight the spotlight it was just excluded from.
      const rim = stateRow ? dwellRim(stateRow.dwell_band) : null;
      colorToBuffer(
        nodeLineColors,
        colorOffset,
        dim ? DIM_NODE_RIM_COLOR : (rim?.color ?? NODE_RIM_COLOR),
      );
      nodeLineWidths[index] =
        NODE_RIM_WIDTH_PX * (dim ? 1 : (rim?.widthScale ?? 1));
    }
  }

  const edgeCount = graph.edgeCount;
  const visibleEdges = new Uint8Array(edgeCount);
  for (let index = 0; index < edgeCount; index += 1) {
    const sourceIndex = arrays.edgeSourceIndex[index] ?? -1;
    const targetIndex = arrays.edgeTargetIndex[index] ?? -1;
    if (sourceIndex < 0 || targetIndex < 0) continue;
    if (nodeHidden[sourceIndex] === 1 || nodeHidden[targetIndex] === 1) {
      continue;
    }
    if (
      asOfEpochSeconds !== null &&
      outsideValidWindow(
        arrays.edgeValidFrom[index],
        arrays.edgeValidTo[index],
        asOfEpochSeconds,
      )
    ) {
      continue;
    }
    visibleEdges[index] = 1;
  }

  return {
    nodeCount,
    nodePositions,
    nodeElevationKnown: elevationSplit.known,
    elevationKnownCount: elevationSplit.knownCount,
    nodeRadii,
    nodeMarkRadii,
    nodeDegree: arrays.nodeDegree,
    nodeFillColors,
    nodeLineColors,
    nodeLineWidths,
    nodeAttributes: {
      length: nodeCount,
      attributes: {
        getPosition: { value: nodePositions, size: 3 },
        // The disc layer draws from the MARK radii: a suppressed node keeps
        // its presence radius for every other reader and simply paints no dot.
        getRadius: { value: nodeMarkRadii, size: 1 },
        getFillColor: { value: nodeFillColors, size: 4 },
        getLineColor: { value: nodeLineColors, size: 4 },
        getLineWidth: { value: nodeLineWidths, size: 1 },
      },
    },
    visibleEdges,
    getNodeId: graph.nodeIdAt,
    getNodeIndexById: graph.nodeIndexOf,
    getNodeLabel: graph.nodeLabelAt,
    getNodeEntityType: graph.entityTypeAt,
  };
}
