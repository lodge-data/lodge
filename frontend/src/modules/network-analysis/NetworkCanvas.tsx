import { memo, useCallback, useEffect, useMemo, useRef, useState } from "react";
import ForceGraph2D, { type ForceGraphMethods } from "react-force-graph-2d";
import { useLatest } from "@/hooks/useLatest";
import { useReducedMotion } from "@/hooks/useReducedMotion";
import {
  BinaryGpuNetworkCanvas,
  type NetworkRenderStats,
} from "./BinaryGpuNetworkCanvas";
import { GpuNetworkCanvas } from "./GpuNetworkCanvas";
import {
  chooseNetworkCanvasRenderer,
  type NetworkCanvasRenderer,
} from "./network-gpu-scene";
import { type PackedNetworkBinaryGraph } from "./network-binary-format";
import { materializeBinaryGraphForForce } from "./network-binary-materialize";
import { withNodeSizes } from "./network-visual-metrics";
import {
  isWebglAvailable,
  lassoPointsToSvgPath,
  type ViewportChange,
} from "@lodge-labs/gpu-graph";
import {
  frozenSimulationProps,
  resolveNetworkRenderPlan,
} from "./network-render-plan";
import { useNetworkLasso } from "./useNetworkLasso";
import { useNodeDragPinning } from "./useNodeDragPinning";
import { useNetworkCanvasPaint } from "./useNetworkCanvasPaint";
import type { ForceGraphNode } from "./network-canvas-types";
import {
  DEFAULT_SIZE_METRIC,
  type GraphEdge,
  type GraphNode,
  type ColorSelection,
  type NetworkCanvasGroupAction,
  type ShapeMode,
  type SizeMetric,
} from "./types";

export interface NetworkCanvasProps {
  /** Whether node names are drawn. Suppresses the candidate build, not just
   *  the layer: with names off there is nothing to rank or lay out.
   *
   *  Required, not defaulted. It shipped optional-with-a-default-of-true and
   *  the pane wired it to the geographic canvas but not this one, so the
   *  control typechecked, rendered, and did nothing in the mode most
   *  operators use. A required prop makes forgetting it a build error. */
  showLabels: boolean;
  nodes: GraphNode[];
  edges: GraphEdge[];
  binaryGraph?: PackedNetworkBinaryGraph | null;
  sizeMetric?: SizeMetric;
  colorSelection?: ColorSelection;
  entityTypeColors?: ReadonlyMap<string, string>;
  minMentionCount?: number;
  highlightedPath: string[];
  highlightedNodeIds?: string[];
  selectedGroupNodeIds?: string[];
  lassoMode?: boolean;
  groupAction?: NetworkCanvasGroupAction | null;
  /** Node to visually highlight as "the detail panel is about this". */
  selectedNodeId: string | null;
  /** Human-readable label for the selected node when the graph payload only
   *  carries an id placeholder. */
  selectedNodeLabel?: string | null;
  onNodeClick: (nodeId: string) => void;
  onNodeRightClick: (nodeId: string, event: MouseEvent) => void;
  onBackgroundClick: () => void;
  onGroupSelectionChange?: (nodeIds: string[]) => void;
  /** Triggers a one-shot camera pan + zoom to this node. Independent
   *  of selection — a selected node does not recenter the camera
   *  unless focusNodeId also points at it. */
  focusNodeId?: string | null;
  /** Node IDs to hide without rebuilding the data array. Hiding via a
   *  side-channel (this prop) keeps `nodes`/`edges` identity stable so
   *  react-force-graph's D3 simulation keeps its x/y/vx/vy mutations
   *  on the same node objects instead of restarting the layout. */
  hiddenIds?: ReadonlySet<string>;
  /** Entity-type keys to emphasize. Non-spotlighted nodes render
   *  faded; empty/undefined means "no spotlight, full opacity". */
  spotlightKeys?: ReadonlySet<string>;
  asOfEpochSeconds?: number | null;
  /** When "entity_type" each type gets a distinct shape; otherwise
   *  every node is a circle. */
  shapeMode?: ShapeMode;
  /** Force the renderer. GPU rendering requires precomputed node
   *  coordinates and falls back to the force renderer when it cannot
   *  preserve the requested visual mode. */
  renderer?: NetworkCanvasRenderer;
  /** GPU-only visual spacing multiplier applied to precomputed
   *  projection coordinates. The force renderer ignores this because
   *  it owns layout through D3 physics. */
  spacingScale?: number;
  /** GPU-only: fires (debounced) with the visible bounds in projection
   *  coordinates, for viewport-streamed windowing of huge graphs. */
  onViewportChange?: (change: ViewportChange) => void;
  /** GPU-only: reports whether user actions have changed canvas positions. */
  onLayoutDirtyChange?: (dirty: boolean) => void;
  /** GPU-only: reports committed coordinate edits for undo/redo history. */
  onNodePositionsCommit?: (
    before: Array<{ nodeId: string; position: [number, number] }>,
    after: Array<{ nodeId: string; position: [number, number] }>,
  ) => void;
  /** GPU-only: reports loaded/visible/rendered counts after filtering and LOD. */
  onRenderStatsChange?: (stats: NetworkRenderStats) => void;
  /** Auto-fit the graph to the node bounds only when this changes -- a real
   *  reload or the "Fit to view" control -- so viewport streaming never
   *  recenters the view. Both renderers honor it: the GPU canvas fits its
   *  camera, the force canvas calls ``zoomToFit``. */
  fitToken?: number;
  /** Force-renderer only: draw the precomputed layout with the physics
   *  simulation frozen (nodes pinned to their ``x``/``y``) plus level-of-detail
   *  culling. Set by the router when WebGL is unavailable so a projection that
   *  would normally render on deck.gl still draws on canvas-2d. */
  staticLayout?: boolean;
}

// Background clicks within this window after a lasso release are swallowed so
// the synthetic ``click`` that follows the drag does not clear the fresh
// selection.
const LASSO_BACKGROUND_CLICK_SUPPRESS_MS = 300;
const LASSO_STROKE = "rgba(103, 232, 249, 0.95)";
const LASSO_FILL = "rgba(34, 211, 238, 0.12)";

function ForceNetworkCanvas({
  nodes,
  edges,
  highlightedPath,
  highlightedNodeIds = [],
  selectedNodeId,
  selectedGroupNodeIds = [],
  lassoMode = false,
  onNodeClick,
  onNodeRightClick,
  onBackgroundClick,
  onGroupSelectionChange,
  onNodePositionsCommit,
  focusNodeId,
  hiddenIds,
  spotlightKeys,
  asOfEpochSeconds = null,
  shapeMode = "none",
  fitToken = 0,
  staticLayout = false,
}: NetworkCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const graphRef = useRef<ForceGraphMethods | undefined>(undefined);
  const needsFitRef = useRef(true);
  const [size, setSize] = useState({ width: 1, height: 1 });
  const prefersReducedMotion = useReducedMotion();
  // Set to ``performance.now()`` when a lasso releases so the synthetic click
  // that follows the drag does not fall through to ``onBackgroundClick``.
  const lassoJustEndedRef = useRef(0);

  // Pin every prop that can change without our consent behind refs.
  // The inner ForceGraph reads these through stable handlers, so a
  // new callback or state value from the parent never bumps graph
  // prop identity and never restarts the D3 simulation.
  const onNodeClickRef = useLatest(onNodeClick);
  const onNodeRightClickRef = useLatest(onNodeRightClick);
  const onBackgroundClickRef = useLatest(onBackgroundClick);
  const hiddenIdsRef = useLatest(hiddenIds);
  const nodesRef = useLatest(nodes);

  const selectedGroupSet = useMemo(
    () => new Set(selectedGroupNodeIds),
    [selectedGroupNodeIds],
  );
  // Read the latest selection inside the one-time drag handlers without
  // rebinding them.
  const selectedGroupSetRef = useLatest(selectedGroupSet);

  // DO NOT clone nodes/edges here — ForceGraph2D mutates each node
  // object (x, y, vx, vy) as the D3 simulation ticks. Cloning on every
  // memo run throws away those mutations and restarts the layout. The
  // parent must produce stable `nodes` / `edges` identity (only rebuild
  // arrays when the content actually changes) for this to work.
  const graphData = useMemo(() => ({ nodes, links: edges }), [nodes, edges]);

  // A ``fitToken`` bump -- the "Fit to view" control or a real reload -- reframes
  // the graph. First load is already framed by the engine-stop auto-fit, so skip
  // the mount value and only refit on later changes to avoid fighting the
  // settling simulation.
  const fitTokenSeenRef = useRef(fitToken);
  useEffect(() => {
    if (fitTokenSeenRef.current === fitToken) return;
    fitTokenSeenRef.current = fitToken;
    graphRef.current?.zoomToFit(250, 32);
  }, [fitToken]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const update = () => {
      const rect = container.getBoundingClientRect();
      setSize({
        width: Math.max(1, Math.floor(rect.width)),
        height: Math.max(1, Math.floor(rect.height)),
      });
    };
    update();
    if (typeof ResizeObserver === "undefined") return;
    const observer = new ResizeObserver(update);
    observer.observe(container);
    return () => observer.disconnect();
  }, []);

  useEffect(() => {
    needsFitRef.current = true;
    graphRef.current?.d3ReheatSimulation();
  }, [nodes, edges, size.width, size.height]);

  useEffect(() => {
    if (focusNodeId && graphRef.current) {
      const node = nodesRef.current.find((n) => n.id === focusNodeId);
      if (node?.x != null && node?.y != null) {
        graphRef.current.centerAt(node.x, node.y, 500);
        graphRef.current.zoom(3, 500);
      }
    }
    // nodesRef is a stable ref from useLatest; listing it satisfies
    // exhaustive-deps without changing effect frequency.
  }, [focusNodeId, nodesRef]);

  // After ``onEngineStop`` pins every node, force-graph's animation
  // cycle stops issuing paint frames (auto-pause-redraw kicks in once
  // the engine is no longer running). A new ``nodeCanvasObject``
  // identity SHOULD wake it up via Kapsule's
  // ``{ triggerUpdate: false, onChange: notifyRedraw }`` declaration,
  // but in practice that path doesn't always fire — so the white
  // selection outline never repaints when ``selectedNodeId`` changes.
  // ``d3ReheatSimulation`` reliably re-engages the rAF loop. Every
  // node is pinned so this produces zero movement, just paints.
  useEffect(() => {
    graphRef.current?.d3ReheatSimulation();
  }, [selectedNodeId, highlightedPath, selectedGroupNodeIds]);

  // Tracks the timestamp of the most recent node click so the wrapper
  // div's click handler can distinguish "user clicked empty canvas"
  // (no recent node click) from "user clicked a node" (recent one).
  // Why we don't pass ``onBackgroundClick`` to ForceGraph2D directly:
  // setting that prop activates an extra-aggressive drag detector
  // inside force-graph (force-graph.js:531-535) that flips
  // ``isPointerDragging`` true on ANY pointermove during pointerdown
  // for mouse input — even sub-pixel jitter the user can't feel —
  // which then suppresses ``onNodeClick`` in pointerup (line 560).
  // Result: clicks on nodes silently disappear. We sidestep that by
  // never passing ``onBackgroundClick`` and recovering background-
  // click handling here in JS.
  const recentNodeClickRef = useRef(0);

  // Stable handlers — deps are refs whose identity never changes, so
  // the callbacks are recreated at most once per component lifetime.
  // Reads latest ref.current at call time (post-render closure).
  const handleNodeClick = useCallback(
    (node: ForceGraphNode) => {
      recentNodeClickRef.current = performance.now();
      if (node.id != null) onNodeClickRef.current?.(String(node.id));
    },
    [onNodeClickRef],
  );

  const handleNodeRightClick = useCallback(
    (node: ForceGraphNode, event: MouseEvent) => {
      if (node.id != null)
        onNodeRightClickRef.current?.(String(node.id), event);
    },
    [onNodeRightClickRef],
  );

  // Fires for every click that bubbles out of the canvas. force-graph
  // dispatches ``onNodeClick`` asynchronously via requestAnimationFrame
  // after pointerup, so by the time we wait one frame here we know
  // whether a node click won the gesture. Anything older than ~50ms
  // is treated as a background click.
  // Gate on ``button === 0`` so a middle-click on a node — which
  // doesn't fire ``onNodeClick`` (force-graph filters to left-click)
  // and so leaves the timestamp stale — doesn't leak through as a
  // background click. Right-click bubbles via ``contextmenu``, not
  // ``click``, so it doesn't reach here.
  const handleWrapperClick = useCallback(
    (event: React.MouseEvent) => {
      if (event.button !== 0) return;
      // A lasso release fires a trailing ``click``; swallow it so the fresh
      // group selection is not immediately cleared by ``onBackgroundClick``.
      if (
        performance.now() - lassoJustEndedRef.current <
        LASSO_BACKGROUND_CLICK_SUPPRESS_MS
      ) {
        return;
      }
      requestAnimationFrame(() => {
        if (performance.now() - recentNodeClickRef.current > 50) {
          onBackgroundClickRef.current?.();
        }
      });
    },
    [onBackgroundClickRef],
  );

  useEffect(() => {
    function handleEscape(event: KeyboardEvent) {
      if (event.key !== "Escape") return;
      // Radix Dialog and friends consume Escape via onEscapeKeyDown
      // and let it bubble afterwards — without this guard a dialog-close
      // would also clear the network selection underneath in a single
      // keystroke, surprising the user.
      if (event.defaultPrevented) return;
      const active = document.activeElement;
      if (active instanceof HTMLElement && active.closest('[role="dialog"]')) {
        return;
      }
      onBackgroundClickRef.current?.();
    }
    window.addEventListener("keydown", handleEscape);
    return () => window.removeEventListener("keydown", handleEscape);
  }, [onBackgroundClickRef]);

  const { handleEngineStop, handleNodeDrag, handleNodeDragEnd } =
    useNodeDragPinning({
      graphRef,
      nodesRef,
      needsFitRef,
      selectedGroupSetRef,
      onNodeClickRef,
      onNodePositionsCommit,
    });

  const {
    lodActive,
    nodeCanvasObject,
    nodePointerAreaPaint,
    linkColor,
    isNodeVisible,
    isLinkVisible,
    handleZoom,
  } = useNetworkCanvasPaint({
    nodes,
    shapeMode,
    staticLayout,
    selectedNodeId,
    highlightedPath,
    highlightedNodeIds,
    selectedGroupSet,
    spotlightKeys,
    asOfEpochSeconds,
    size,
    hiddenIdsRef,
    graphRef,
    nodesRef,
  });
  // Pinned for the lasso pointer handlers so their one-time listener binding can
  // read the latest visibility predicate (which depends on lodActive) without
  // re-binding.
  const isNodeVisibleRef = useLatest(isNodeVisible);

  const {
    lassoState,
    handleLassoPointerDown,
    handleLassoPointerMove,
    handleLassoPointerUp,
  } = useNetworkLasso({
    containerRef,
    graphRef,
    nodesRef,
    hiddenIdsRef,
    isNodeVisibleRef,
    lassoJustEndedRef,
    lassoMode,
    onGroupSelectionChange,
  });
  // Pan is disabled whenever the lasso toggle is on or a lasso is mid-drag, so a
  // background drag draws a selection instead of moving the camera -- mirroring
  // the GPU renderer's ``dragPan: !lassoActive``.
  const lassoActive = lassoMode || lassoState !== null;

  // Static layout draws the supplied positions, so strip d3-force's layout
  // forces entirely -- ``cooldownTicks=0`` already prevents ticks, this also
  // avoids building a 15k-node charge quadtree if anything reheats.
  useEffect(() => {
    if (!staticLayout) return;
    const graph = graphRef.current;
    if (!graph) return;
    graph.d3Force("charge", null);
    graph.d3Force("link", null);
    graph.d3Force("center", null);
  }, [staticLayout, graphData]);

  const { warmupTicks, cooldownTicks: baseCooldownTicks } =
    frozenSimulationProps(staticLayout);
  // Reduced-motion users skip the settle animation on the live layout; the
  // static path is already frozen at 0 ticks.
  const cooldownTicks =
    !staticLayout && prefersReducedMotion ? 0 : baseCooldownTicks;

  return (
    <div
      ref={containerRef}
      className="relative h-full w-full overflow-hidden"
      onClick={handleWrapperClick}
      onPointerDown={handleLassoPointerDown}
      onPointerMove={handleLassoPointerMove}
      onPointerUp={handleLassoPointerUp}
      onPointerCancel={handleLassoPointerUp}
    >
      <ForceGraph2D
        ref={graphRef}
        width={size.width}
        height={size.height}
        graphData={graphData}
        nodeId="id"
        nodeCanvasObject={nodeCanvasObject}
        nodePointerAreaPaint={nodePointerAreaPaint}
        nodeVisibility={lodActive ? isNodeVisible : undefined}
        linkVisibility={lodActive ? isLinkVisible : undefined}
        linkColor={linkColor}
        linkDirectionalArrowLength={3}
        linkDirectionalArrowRelPos={1}
        onNodeClick={handleNodeClick}
        onNodeRightClick={handleNodeRightClick}
        onNodeDrag={handleNodeDrag}
        onNodeDragEnd={handleNodeDragEnd}
        onEngineStop={handleEngineStop}
        onZoom={lodActive ? handleZoom : undefined}
        // While a lasso is engaged (toggle on or mid-drag) background pan is
        // disabled so the drag draws a selection instead of moving the camera.
        enablePanInteraction={!lassoActive}
        backgroundColor="#09090b"
        // Static (WebGL-off) layout draws the supplied positions frozen (0
        // ticks); the live layout runs a warmup then a settle animation, except
        // reduced-motion users who get the converged state at 0 cooldown ticks.
        cooldownTicks={cooldownTicks}
        warmupTicks={warmupTicks}
      />
      {lassoState && lassoState.points.length > 1 ? (
        <svg
          className="pointer-events-none absolute inset-0"
          width={size.width}
          height={size.height}
        >
          <path
            d={lassoPointsToSvgPath(lassoState.points)}
            fill={LASSO_FILL}
            stroke={LASSO_STROKE}
            strokeWidth={1.5}
            strokeLinejoin="round"
          />
        </svg>
      ) : null}
    </div>
  );
}

const MemoForceNetworkCanvas = memo(ForceNetworkCanvas);

function NetworkCanvasRouter(props: NetworkCanvasProps) {
  // Probe once per mount. The BinaryGpu/Gpu canvases carry their own runtime
  // WebGL guard for a context lost after mounting; this decides the initial
  // render target so a WebGL-off browser never even constructs a deck.gl Deck.
  const [webglAvailable] = useState<boolean>(isWebglAvailable);
  const shapeMode = props.shapeMode ?? "none";
  const gpuCapable =
    chooseNetworkCanvasRenderer(props.renderer, props.nodes, shapeMode) ===
    "gpu";
  const plan = resolveNetworkRenderPlan({
    webglAvailable,
    hasBinaryGraph: !!props.binaryGraph,
    nodeCount: props.nodes.length,
    gpuCapable,
  });

  // Materialize the packed projection into plain nodes/edges only for the
  // WebGL-off fallback. Nodes arrive pinned (``fx``/``fy``) so the frozen
  // simulation cannot drift them off their projected coordinates: materialized
  // binary nodes are pinned by ``materializeBinaryGraphForForce``; positioned
  // GPU-path nodes are pinned here without mutating the parent's node objects.
  // Materialized once per artifact; the size mode only re-scales ``val``.
  const materialized = useMemo(
    () =>
      plan === "force-static" && props.binaryGraph
        ? materializeBinaryGraphForForce(props.binaryGraph, props.colorSelection, props.entityTypeColors)
        : null,
    [plan, props.binaryGraph, props.colorSelection, props.entityTypeColors],
  );
  const sizeMetric = props.sizeMetric ?? DEFAULT_SIZE_METRIC;
  const staticData = useMemo(() => {
    if (plan !== "force-static") return null;
    if (materialized) {
      return {
        nodes: withNodeSizes(materialized.nodes, sizeMetric),
        edges: materialized.edges,
      };
    }
    return {
      nodes: props.nodes.map((node) =>
        node.fx == null && node.x != null
          ? { ...node, fx: node.x, fy: node.y }
          : node,
      ),
      edges: props.edges,
    };
  }, [plan, materialized, sizeMetric, props.nodes, props.edges]);

  if (plan === "force-static" && staticData) {
    return (
      <MemoForceNetworkCanvas
        {...props}
        nodes={staticData.nodes}
        edges={staticData.edges}
        binaryGraph={null}
        shapeMode={shapeMode}
        staticLayout
      />
    );
  }
  if (plan === "binary-gpu") {
    return <BinaryGpuNetworkCanvas {...props} />;
  }
  if (plan === "gpu") {
    return <GpuNetworkCanvas {...props} />;
  }
  return <MemoForceNetworkCanvas {...props} shapeMode={shapeMode} />;
}

// React.memo with default shallow compare — now safe because every
// callback prop is ref-pinned in the renderer implementations and the
// non-callback props only change when their content actually changes.
export const NetworkCanvas = memo(NetworkCanvasRouter);
