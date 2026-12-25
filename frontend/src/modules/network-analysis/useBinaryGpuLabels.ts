import { useCallback, useMemo } from "react";
import {
  DEFAULT_LABEL_COLOR,
  SELECTED_NODE_COLOR,
  dimColor,
  compareLabelRank,
  declutterLabels,
  labelBoxSize,
  selectTopIndices,
  AMBIENT_LABEL_BUDGET,
  displayNodeLabel,
  LABEL_FONT_SIZE,
  nodeLabelAnchor,
  PINNED_LABEL_BUDGET,
  SMALL_VIEW_LABEL_LIMIT,
  type GraphLabelDatum,
  type ViewportBounds,
} from "@lodge-labs/gpu-graph";

/**
 * Resolve overlap among already-ranked labels at a given zoom.
 *
 * The orthographic camera scales world units by ``2 ** zoom``, uniformly, so
 * this is a pan-invariant pixel space: the offset between two nodes changes
 * with zoom but never with where the camera is centred.
 */
/** Stable empty result, so a pane with names switched off does not hand the
 *  layer memo a fresh array on every render. */
const EMPTY_LABELS: GraphLabelDatum[] = [];

function declutterAt(
  labels: readonly GraphLabelDatum[],
  zoom: number,
): GraphLabelDatum[] {
  const scale = 2 ** zoom;
  return declutterLabels(labels, {
    anchor: (label) => ({
      x: label.position[0] * scale,
      y: label.position[1] * scale,
      offsetY: label.offset[1],
      ...labelBoxSize(label.label, LABEL_FONT_SIZE),
    }),
    pinned: (label) => label.rank.tier === "pinned",
  });
}
import type { BinaryGpuScene } from "./binaryGpuScene";
import type { GraphNode } from "./types";

interface UseBinaryGpuLabelsParams {
  scene: BinaryGpuScene;
  nodes: GraphNode[];
  size: { width: number; height: number };
  hiddenIds?: ReadonlySet<string>;
  highlightedPath: string[];
  highlightedNodeIds: string[];
  selectedGroupNodeIds: string[];
  selectedNodeId: string | null;
  selectedNodeLabel?: string | null;
  interactionIndexById: Map<string, number>;
  interactionNodeIds: string[];
  viewportLabelBounds: ViewportBounds | null;
  /** Whether names are drawn at all. Checked before the candidate scan, not
   *  after: with names off there is no reason to walk the node buffer, decode
   *  label strings out of the artifact, or resolve overlap. */
  showLabels: boolean;
  /** Camera zoom, already quantized by the canvas. Only the declutter reads
   *  it: the orthographic camera scales by ``2 ** zoom``, so it is what turns
   *  world coordinates into the pixels an overlap is measured in. */
  zoom: number;
  getNodeIndexById: (id: string) => number | undefined;
}

export function useBinaryGpuLabels(params: UseBinaryGpuLabelsParams) {
  const {
    scene,
    nodes,
    size,
    hiddenIds,
    highlightedPath,
    highlightedNodeIds,
    selectedGroupNodeIds,
    selectedNodeId,
    selectedNodeLabel,
    interactionIndexById,
    interactionNodeIds,
    viewportLabelBounds,
    showLabels,
    zoom,
    getNodeIndexById,
  } = params;

  const interactionLabelNodeIds = useMemo(() => {
    if (!showLabels) return [];
    const selectedGroupSet = new Set(selectedGroupNodeIds);
    const requested =
      selectedGroupNodeIds.length === 0
        ? interactionNodeIds
        : interactionNodeIds.filter((id) => !selectedGroupSet.has(id));
    if (requested.length <= PINNED_LABEL_BUDGET) return requested;
    // These are drawn whatever they overlap, so the set has to be bounded or
    // the bypass becomes the smear it exists to prevent. The highlight
    // commands fill it from arbitrary entity-id lists with no cap of their
    // own. Best-connected first, so which names survive does not depend on the
    // order the ids happened to arrive in.
    return [...requested]
      .sort(
        (a, b) =>
          (scene.nodeDegree[getNodeIndexById(b) ?? -1] ?? 0) -
          (scene.nodeDegree[getNodeIndexById(a) ?? -1] ?? 0),
      )
      .slice(0, PINNED_LABEL_BUDGET);
  }, [
    getNodeIndexById,
    interactionNodeIds,
    scene.nodeDegree,
    selectedGroupNodeIds,
    showLabels,
  ]);
  const interactionNodeById = useMemo(() => {
    if (interactionLabelNodeIds.length === 0)
      return new Map<string, GraphNode>();
    const requested = new Set(interactionLabelNodeIds);
    const lookup = new Map<string, GraphNode>();
    for (const node of nodes) {
      const id = String(node.id);
      if (requested.has(id)) lookup.set(id, node);
    }
    return lookup;
  }, [interactionLabelNodeIds, nodes]);
  const interactionLabels = useMemo(
    () =>
      interactionLabelNodeIds.flatMap((id) => {
        const nodeIndex = interactionIndexById.get(id) ?? -1;
        const positionOffset = nodeIndex * 3;
        const node = interactionNodeById.get(id);
        const label = displayNodeLabel(
          id === selectedNodeId && selectedNodeLabel
            ? selectedNodeLabel
            : (node?.label ?? scene.getNodeLabel(nodeIndex)),
          id,
        );
        if (!label) return [];
        return {
          id,
          label,
          color:
            id === selectedNodeId
              ? SELECTED_NODE_COLOR
              : selectedNodeId !== null
                ? dimColor(DEFAULT_LABEL_COLOR, 0.15)
                : DEFAULT_LABEL_COLOR,
          rank: {
            tier: "pinned" as const,
            degree: scene.nodeDegree[nodeIndex] ?? 0,
            radius: scene.nodeRadii[nodeIndex] ?? 0,
          },
          ...nodeLabelAnchor(
            scene.nodePositions[positionOffset] ?? 0,
            scene.nodePositions[positionOffset + 1] ?? 0,
            scene.nodeRadii[nodeIndex] || 4,
          ),
        };
      }),
    [
      interactionIndexById,
      interactionLabelNodeIds,
      interactionNodeById,
      scene,
      selectedNodeId,
      selectedNodeLabel,
    ],
  );
  const viewportLabels = useMemo(() => {
    if (!showLabels) return [];
    // No zoom gate. It used to withhold every name below zoom 1.2, because
    // before overlap was resolved the only way to stop a large graph painting
    // thousands of names was to paint none. That is now the declutter's job,
    // and gating on zoom instead meant a graph showed no names at all until
    // an operator had zoomed most of the way in -- exactly the information
    // the labels exist to give them while they are still looking for it.
    //
    // The bounds cull stays, but only as a cheap way to prefer what is on
    // screen. A small drawn set skips it: below the limit there is nothing to
    // cull for, and an unlabelled sparse view reads as broken. Keyed on
    // VISIBLE nodes, not buffer length -- a hop/entity-filtered view of a huge
    // graph keeps every node in the buffers at radius 0, so nodeCount stays
    // large while only a handful draw.
    const labelEverything = scene.nodeStats.visible <= SMALL_VIEW_LABEL_LIMIT;
    const bounds =
      labelEverything || size.width <= 1 || size.height <= 1
        ? null
        : viewportLabelBounds;
    const highlightSet = new Set(highlightedPath);
    const nodeHighlightSet = new Set(highlightedNodeIds);
    const selectedGroupSet = new Set(selectedGroupNodeIds);
    // Never double-paint a node the scene's own base labels already name.
    const sceneLabeledIds = new Set(scene.labels.map((label) => label.id));

    // Bounded selection rather than gather-then-sort. Ungating the zoom means
    // this now runs when the whole graph is in view, where every node passes
    // the cull: sorting them to keep a few hundred would be an n log n pass
    // over the entire buffer on every camera settle. A bounded heap is one
    // pass with at most `limit` live entries, and only decodes a label string
    // for an index that already beats the running threshold.
    const selected = selectTopIndices({
      count: scene.nodeCount,
      limit: AMBIENT_LABEL_BUDGET,
      eligible: (index) => {
        if (scene.nodeRadii[index] <= 0) return false;
        if (bounds) {
          const positionOffset = index * 3;
          const x = scene.nodePositions[positionOffset];
          const y = scene.nodePositions[positionOffset + 1];
          if (
            x < bounds.minX ||
            x > bounds.maxX ||
            y < bounds.minY ||
            y > bounds.maxY
          ) {
            return false;
          }
        }
        const id = scene.getNodeId(index);
        if (hiddenIds?.has(id)) return false;
        return !(
          id === selectedNodeId ||
          highlightSet.has(id) ||
          nodeHighlightSet.has(id) ||
          selectedGroupSet.has(id) ||
          sceneLabeledIds.has(id)
        );
      },
      // Connectivity, matching how the survivors are ranked downstream. A
      // budget picked on drawn size feeding a filter resolved on degree would
      // fight: the best-connected names could be cut before the filter saw
      // them.
      scoreAt: (index) => scene.nodeDegree[index] ?? 0,
      admit: (index) =>
        !!displayNodeLabel(scene.getNodeLabel(index), scene.getNodeId(index)),
    });

    const labels: GraphLabelDatum[] = [];
    for (const index of selected) {
      const id = scene.getNodeId(index);
      const label = displayNodeLabel(scene.getNodeLabel(index), id);
      if (!label) continue;
      const positionOffset = index * 3;
      labels.push({
        id,
        label,
        color:
          id === selectedNodeId
            ? SELECTED_NODE_COLOR
            : selectedNodeId !== null
              ? dimColor(DEFAULT_LABEL_COLOR, 0.15)
              : DEFAULT_LABEL_COLOR,
        rank: {
          tier: "ambient" as const,
          degree: scene.nodeDegree[index] ?? 0,
          radius: scene.nodeRadii[index] ?? 0,
        },
        ...nodeLabelAnchor(
          scene.nodePositions[positionOffset],
          scene.nodePositions[positionOffset + 1],
          scene.nodeRadii[index] || 4,
        ),
      });
    }
    return labels;
  }, [
    showLabels,
    size,
    viewportLabelBounds,
    highlightedPath,
    highlightedNodeIds,
    selectedGroupNodeIds,
    selectedNodeId,
    hiddenIds,
    scene,
  ]);
  /** Every candidate, ranked. Overlap is resolved from this, both for the
   *  settled scene below and again for live positions during a simulation. */
  const rankedLabels = useMemo(() => {
    // The scene builds its own base labels, so the toggle has to be checked
    // here too and not only where the candidates above are gathered.
    if (!showLabels) return EMPTY_LABELS;
    if (viewportLabels.length === 0 && interactionLabels.length === 0) {
      return scene.labels;
    }
    // Deduped by id, not merely concatenated: a selected or highlighted node
    // is named by BOTH the scene's own priority labels and the interaction
    // set, and two identical strings drawn at one position render as bolder,
    // slightly-smeared text. Sorted first, so the copy that survives is the
    // higher-ranked one.
    const merged = [
      ...scene.labels,
      ...interactionLabels,
      ...viewportLabels,
    ].sort((a, b) => compareLabelRank(a.rank, b.rank));
    const seen = new Set<string>();
    return merged.filter((label) => {
      if (seen.has(label.id)) return false;
      seen.add(label.id);
      return true;
    });
  }, [interactionLabels, scene.labels, showLabels, viewportLabels]);

  /**
   * The labels actually drawn, after overlap is resolved in screen space.
   *
   * The pane used to draw every label it selected, so a dense cluster's names
   * landed on the same pixels and composited into an unreadable block. The
   * budget upstream bounds how many names are CONSIDERED; this decides how
   * many fit, which a count cap cannot answer (see ``declutterLabels`` in
   * ``@lodge-labs/gpu-graph``).
   *
   * Nothing is lost on a sparse view: labels that do not overlap are all kept,
   * so the "small drawn sets read as broken when unlabelled" guarantee now
   * holds by construction rather than by exemption.
   */
  const labelData = useMemo(
    () => declutterAt(rankedLabels, zoom),
    [rankedLabels, zoom],
  );

  /**
   * The drawn labels moved onto live positions, mid-drag or mid-simulation.
   *
   * Decluttered again rather than reusing the settled survivors. A simulation
   * moves every node for seconds, so a frozen set would smear for the whole
   * settle -- the exact failure this pass exists to remove, reappearing
   * whenever the graph is in motion -- and labels dropped as overlapping would
   * stay dropped after their nodes had moved apart. Re-running is affordable
   * because this already returns a fresh array per call, so the layer was
   * rebuilding every frame regardless; the added cost is CPU-only and bounded
   * by the same few hundred candidates.
   */
  const labelsForNodePositions = useCallback(
    (nodePositions: Float32Array): GraphLabelDatum[] => {
      if (rankedLabels.length === 0) return rankedLabels;
      const moved = rankedLabels.map((label) => {
        const nodeIndex = getNodeIndexById(label.id);
        if (nodeIndex == null) return label;
        const positionOffset = nodeIndex * 3;
        const x = nodePositions[positionOffset];
        const y = nodePositions[positionOffset + 1];
        if (!Number.isFinite(x) || !Number.isFinite(y)) return label;
        return {
          ...label,
          position: [x, y, label.position[2] ?? 0] as [number, number, number],
        };
      });
      return declutterAt(moved, zoom);
    },
    [getNodeIndexById, rankedLabels, zoom],
  );

  return { labelData, labelsForNodePositions };
}
