import { outsideValidWindow } from "./graph-types";
import { useCallback, useMemo, useRef } from "react";
import type { MutableRefObject } from "react";
import type { ForceGraphMethods } from "react-force-graph-2d";
import { useLatest } from "@/hooks/useLatest";
import { drawShape, shapeForKey } from "./network-shape-utils";
import {
  highlightedPathEdgeKeys,
  isHighlightedPathEdge,
} from "./networkPathGraph";
import {
  boundsArea,
  computePointBounds,
  isNodeDrawn,
  lodRankBudget,
  type LodPoint,
  type LodViewport,
} from "./network-static-lod";
import type { ForceGraphLink, ForceGraphNode } from "./network-canvas-types";
import type { GraphEdge, GraphNode, ShapeMode } from "./types";

// Level-of-detail thresholds for the static (WebGL-off) canvas-2d path. Below
// the floor the whole graph is drawn every frame; at or above it, only the
// highest-ranked nodes inside the viewport are drawn so a 15k-node projection
// stays navigable on canvas-2d (see ``network-static-lod``).
const STATIC_LOD_NODE_FLOOR = 2_000;
const STATIC_LOD_TARGET_DRAWN = 2_000;

// Group-selection + lasso chrome. Cyan matches the GPU renderer's selection
// palette (``SELECTED_NODE_COLOR`` / lasso stroke in ``BinaryGpuNetworkCanvas``)
// so a lasso looks the same whichever renderer draws the graph.
const GROUP_SELECTION_STROKE = "rgba(0, 229, 255, 0.95)";

function viewportPad(viewport: LodViewport | null): number {
  if (!viewport) return 0;
  const width = viewport.maxX - viewport.minX;
  const height = viewport.maxY - viewport.minY;
  return Math.max(width, height) * 0.1;
}

interface UseNetworkCanvasPaintParams {
  nodes: GraphNode[];
  shapeMode: ShapeMode;
  staticLayout: boolean;
  selectedNodeId: string | null;
  highlightedPath: string[];
  highlightedNodeIds: string[];
  selectedGroupSet: Set<string>;
  spotlightKeys?: ReadonlySet<string>;
  asOfEpochSeconds?: number | null;
  size: { width: number; height: number };
  hiddenIdsRef: MutableRefObject<ReadonlySet<string> | undefined>;
  graphRef: MutableRefObject<ForceGraphMethods | undefined>;
  nodesRef: MutableRefObject<GraphNode[]>;
}

export function useNetworkCanvasPaint(params: UseNetworkCanvasPaintParams) {
  const {
    nodes,
    shapeMode,
    staticLayout,
    selectedNodeId,
    highlightedPath,
    highlightedNodeIds,
    selectedGroupSet,
    spotlightKeys,
    asOfEpochSeconds = null,
    size,
    hiddenIdsRef,
    graphRef,
    nodesRef,
  } = params;

  const sizeRef = useLatest(size);

  // Level-of-detail state for the static (WebGL-off) path. ``lodActive`` gates
  // the culling so small graphs and the normal force layout are unaffected.
  const lodActive = staticLayout && nodes.length > STATIC_LOD_NODE_FLOOR;
  const graphArea = useMemo(
    () => (lodActive ? boundsArea(computePointBounds(nodes)) : 0),
    [lodActive, nodes],
  );
  const lodViewportRef = useRef<LodViewport | null>(null);
  const lodBudgetRef = useRef<number>(STATIC_LOD_TARGET_DRAWN);

  // ``selectedNodeId`` and the highlight set flow through callback deps
  // (not refs) so the paint callbacks recreate on change. force-graph
  // declares ``nodeCanvasObject``/``linkColor`` as
  // ``{ triggerUpdate: false, onChange: notifyRedraw }`` (see
  // ``node_modules/force-graph/src/canvas-force-graph.js``), meaning a
  // new callback identity triggers a single repaint without restarting
  // the simulation. Without this, the simulation freezes after
  // ``onEngineStop`` pins everything and the white selection outline
  // never repaints when the user clicks a different node.
  const highlightSet = useMemo(
    () => new Set(highlightedPath),
    [highlightedPath],
  );
  const highlightedEdgeKeys = useMemo(
    () => highlightedPathEdgeKeys(highlightedPath),
    [highlightedPath],
  );
  const nodeHighlightSet = useMemo(
    () => new Set(highlightedNodeIds),
    [highlightedNodeIds],
  );

  // Precompute entity_type → shape once per data/mode change so the
  // per-frame paint loop is a Map lookup instead of a per-node string
  // hash. Empty when shape mode is off.
  const shapeByType = useMemo(() => {
    if (shapeMode !== "entity_type") return null;
    const map = new Map<string, string>();
    for (const n of nodes) {
      if (n.entity_type && !map.has(n.entity_type)) {
        map.set(n.entity_type, shapeForKey(n.entity_type));
      }
    }
    return map;
  }, [nodes, shapeMode]);

  // spotlightKeys + shapeByType are listed as deps (not ref-pinned) so
  // toggling them recreates these callbacks, which ForceGraph2D picks
  // up as a prop change and repaints. graphData identity is preserved
  // above, so the D3 simulation is not restarted.
  const nodeCanvasObject = useCallback(
    (
      node: ForceGraphNode,
      ctx: CanvasRenderingContext2D,
      globalScale: number,
    ) => {
      const id = node.id != null ? String(node.id) : "";
      if (hiddenIdsRef.current?.has(id)) return;

      const x = node.x ?? 0;
      const y = node.y ?? 0;
      const size = Math.sqrt(node.val ?? 4) * 2;
      const isSelected = id === selectedNodeId;
      const isInPath = highlightSet.has(id);
      const isNodeHighlighted = nodeHighlightSet.has(id);

      const dim =
        !isSelected &&
        (selectedNodeId !== null ||
          (!!spotlightKeys &&
            spotlightKeys.size > 0 &&
            !!node.entity_type &&
            !spotlightKeys.has(node.entity_type)));

      const shape =
        (shapeByType &&
          node.entity_type &&
          shapeByType.get(node.entity_type)) ||
        "circle";

      const showLabel =
        (!dim || selectedNodeId !== null) &&
        (globalScale > 1.5 || isSelected || isInPath || isNodeHighlighted);

      const prevAlpha = ctx.globalAlpha;
      if (dim) ctx.globalAlpha = 0.15;

      ctx.fillStyle = isSelected ? "#ffffff" : (node.color ?? "#6366f1");
      drawShape(ctx, shape, x, y, size);

      if (!dim && (isInPath || isNodeHighlighted)) {
        ctx.strokeStyle = "#f59e0b";
        ctx.lineWidth = isNodeHighlighted ? 2 : 1.5;
        ctx.stroke();
      }

      // Group-selection ring (lasso / group toolbar). Drawn at full opacity even
      // when the node is spotlight-dimmed so the selection always reads clearly.
      if (selectedGroupSet.has(id)) {
        ctx.globalAlpha = 1;
        ctx.beginPath();
        ctx.arc(x, y, size + 2, 0, Math.PI * 2);
        ctx.strokeStyle = GROUP_SELECTION_STROKE;
        ctx.lineWidth = 2;
        ctx.stroke();
        if (dim) ctx.globalAlpha = 0.15;
      }

      if (showLabel && node.label) {
        const fontSize = Math.max(10 / globalScale, 2);
        ctx.font = `${isSelected ? "bold " : ""}${fontSize}px sans-serif`;
        ctx.textAlign = "center";
        ctx.textBaseline = "top";
        ctx.fillStyle = isSelected ? "#00e5ff" : "rgba(255, 255, 255, 0.9)";
        ctx.fillText(node.label, x, y + size + 1);
      }

      ctx.globalAlpha = prevAlpha;
    },
    [
      hiddenIdsRef,
      selectedNodeId,
      highlightSet,
      nodeHighlightSet,
      selectedGroupSet,
      spotlightKeys,
      shapeByType,
    ],
  );

  const nodePointerAreaPaint = useCallback(
    (node: ForceGraphNode, color: string, ctx: CanvasRenderingContext2D) => {
      const id = node.id != null ? String(node.id) : "";
      if (hiddenIdsRef.current?.has(id)) return;
      const size = Math.sqrt(node.val ?? 4) * 2 + 2;
      const shape =
        (shapeByType &&
          node.entity_type &&
          shapeByType.get(node.entity_type)) ||
        "circle";
      ctx.fillStyle = color;
      drawShape(ctx, shape, node.x ?? 0, node.y ?? 0, size);
    },
    [hiddenIdsRef, shapeByType],
  );

  const linkColor = useCallback(
    (link: ForceGraphLink) => {
      const srcId =
        typeof link.source === "object" && link.source !== null
          ? link.source.id
          : link.source;
      const tgtId =
        typeof link.target === "object" && link.target !== null
          ? link.target.id
          : link.target;
      const src = srcId != null ? String(srcId) : "";
      const tgt = tgtId != null ? String(tgtId) : "";
      const hidden = hiddenIdsRef.current;
      if (hidden && (hidden.has(src) || hidden.has(tgt))) {
        return "rgba(0, 0, 0, 0)";
      }

      if (spotlightKeys && spotlightKeys.size > 0) {
        const srcType =
          typeof link.source === "object" && link.source !== null
            ? link.source.entity_type
            : undefined;
        const tgtType =
          typeof link.target === "object" && link.target !== null
            ? link.target.entity_type
            : undefined;
        const srcDim = !!srcType && !spotlightKeys.has(srcType);
        const tgtDim = !!tgtType && !spotlightKeys.has(tgtType);
        if (srcDim || tgtDim) return "rgba(255, 255, 255, 0.04)";
      }

      if (asOfEpochSeconds != null) {
        const edge = link as GraphEdge;
        if (
          outsideValidWindow(edge.valid_from, edge.valid_to, asOfEpochSeconds)
        ) {
          return "rgba(255, 255, 255, 0.04)";
        }
      }

      if (
        isHighlightedPathEdge(highlightedEdgeKeys, link as GraphEdge) ||
        (src && tgt && nodeHighlightSet.has(src) && nodeHighlightSet.has(tgt))
      ) {
        return "#f59e0b";
      }
      if (highlightedEdgeKeys.size > 0) {
        return "rgba(255, 255, 255, 0.025)";
      }
      if (selectedNodeId !== null) return "rgba(255, 255, 255, 0.025)";
      return "rgba(255, 255, 255, 0.15)";
    },
    [
      hiddenIdsRef,
      highlightedEdgeKeys,
      nodeHighlightSet,
      spotlightKeys,
      asOfEpochSeconds,
      selectedNodeId,
    ],
  );

  // --- Static-layout LOD (WebGL-off canvas-2d path) ---
  //
  // force-graph draws every node whose ``nodeVisibility`` accessor returns true
  // on each frame (it has no built-in viewport culling), so for a 15k-node
  // projection we cull to the highest-ranked nodes inside the current viewport.
  // The zoom transform is captured on pan/zoom and read from refs during the
  // per-frame accessor so culling tracks the camera without recreating props.
  const isNodeVisible = useCallback(
    (node: ForceGraphNode) => {
      const id = node.id != null ? String(node.id) : "";
      if (hiddenIdsRef.current?.has(id)) return false;
      if (!lodActive || id === selectedNodeId) return true;
      const viewport = lodViewportRef.current;
      return isNodeDrawn(
        node as LodPoint,
        viewport,
        lodBudgetRef.current,
        viewportPad(viewport),
      );
    },
    [hiddenIdsRef, lodActive, selectedNodeId],
  );

  const isLinkVisible = useCallback(
    (link: ForceGraphLink) => {
      if (!lodActive) return true;
      const src = link.source;
      const tgt = link.target;
      // After the simulation initializes, force-graph replaces the source/target
      // ids with the resolved node objects (carrying x/y/lod_rank).
      const srcNode = typeof src === "object" && src !== null ? src : null;
      const tgtNode = typeof tgt === "object" && tgt !== null ? tgt : null;
      if (!srcNode || !tgtNode) return true;
      return (
        isNodeVisible(srcNode as ForceGraphNode) &&
        isNodeVisible(tgtNode as ForceGraphNode)
      );
    },
    [lodActive, isNodeVisible],
  );

  const handleZoom = useCallback(() => {
    if (!lodActive) return;
    const graph = graphRef.current;
    if (!graph) return;
    const { width, height } = sizeRef.current;
    const topLeft = graph.screen2GraphCoords(0, 0);
    const bottomRight = graph.screen2GraphCoords(width, height);
    const viewport: LodViewport = {
      minX: Math.min(topLeft.x, bottomRight.x),
      minY: Math.min(topLeft.y, bottomRight.y),
      maxX: Math.max(topLeft.x, bottomRight.x),
      maxY: Math.max(topLeft.y, bottomRight.y),
    };
    lodViewportRef.current = viewport;
    lodBudgetRef.current = lodRankBudget(
      graphArea,
      boundsArea(viewport),
      STATIC_LOD_TARGET_DRAWN,
      nodesRef.current.length,
    );
  }, [lodActive, graphArea, sizeRef, nodesRef, graphRef]);

  return {
    lodActive,
    nodeCanvasObject,
    nodePointerAreaPaint,
    linkColor,
    isNodeVisible,
    isLinkVisible,
    handleZoom,
  };
}
