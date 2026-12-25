import { useCallback, useRef } from "react";
import type { MutableRefObject } from "react";
import type { ForceGraphMethods } from "react-force-graph-2d";
import { useLatest } from "@/hooks/useLatest";
import { buildSingleNodeDragPositionCommit } from "./networkCanvasUndo";
import type { ForceGraphNode } from "./network-canvas-types";
import type { GraphNode } from "./types";

// Screen-pixel distance below which a drag-end is treated as a click.
// force-graph's internal threshold for "drag, not click" is 5px (see
// DRAG_CLICK_TOLERANCE_PX in node_modules/force-graph/src/force-graph.js
// — once a gesture exceeds 5px, the library suppresses ``onNodeClick``
// and only fires ``onNodeDragEnd``). 10px gives a comfortable recovery
// window for users with trackpad jitter or a slightly trembly hand.
const CLICK_RECOVERY_THRESHOLD_PX = 10;

interface UseNodeDragPinningParams {
  graphRef: MutableRefObject<ForceGraphMethods | undefined>;
  nodesRef: MutableRefObject<GraphNode[]>;
  needsFitRef: MutableRefObject<boolean>;
  selectedGroupSetRef: MutableRefObject<Set<string>>;
  onNodeClickRef: MutableRefObject<(nodeId: string) => void>;
  onNodePositionsCommit?: (
    before: Array<{ nodeId: string; position: [number, number] }>,
    after: Array<{ nodeId: string; position: [number, number] }>,
  ) => void;
}

export function useNodeDragPinning(params: UseNodeDragPinningParams) {
  const {
    graphRef,
    nodesRef,
    needsFitRef,
    selectedGroupSetRef,
    onNodeClickRef,
    onNodePositionsCommit,
  } = params;

  const onNodePositionsCommitRef = useLatest(onNodePositionsCommit);

  // Snapshot of the group's start positions while a group-drag is in flight, so
  // every selected node moves rigidly with the grabbed one. Null between drags.
  const groupDragRef = useRef<{
    positions: Map<string, [number, number]>;
  } | null>(null);

  // The simulation reheats on every mousedown — d3-drag fires
  // ``dragstart`` even when the user just clicks without moving, which
  // calls ``simulation.alphaTarget(0.3).restart()``. Without pinning,
  // unpinned nodes drift toward the force equilibrium for the duration
  // of the cooldown, producing the "graph re-renders on click" bug.
  //
  // The fix: pin every node the moment the simulation naturally settles
  // (``onEngineStop``). Subsequent reheats — clicks, React re-renders,
  // canvas resizes — find every node already locked, so nothing moves.
  // Drags still work because react-force-graph's internal drag handler
  // updates the dragged node's fx/fy each frame to follow the cursor.
  //
  // react-force-graph's design mutates each node object in place
  // (x, y, vx, vy, fx, fy) on every simulation tick, and we follow the
  // same contract here.
  const pinNode = (n: ForceGraphNode) => {
    if (n.x != null) n.fx = n.x;
    if (n.y != null) n.fy = n.y;
  };

  // Move a node to a position and pin it there. Kept as a helper (like
  // ``pinNode``) so the mutation happens on a plain parameter rather than
  // directly on a hook-returned array element.
  const moveNodeTo = (n: ForceGraphNode, x: number, y: number) => {
    n.x = x;
    n.y = y;
    n.fx = x;
    n.fy = y;
  };

  const handleEngineStop = useCallback(() => {
    for (const n of nodesRef.current) pinNode(n);
    if (!needsFitRef.current) return;
    needsFitRef.current = false;
    requestAnimationFrame(() => {
      graphRef.current?.zoomToFit(250, 32);
    });
  }, [nodesRef, needsFitRef, graphRef]);

  // force-graph suppresses ``onNodeClick`` once a gesture exceeds 5px
  // of screen movement. Trackpad jitter or a slightly trembly hand
  // routinely crosses that threshold, so ordinary click intents land
  // in ``onNodeDragEnd`` instead and the user has to retry 3-4 times
  // to land a click. Recover by treating a drag-end with a short
  // screen-space translate as a click. ``translate`` is in graph
  // units; multiply by the current zoom factor to compare against the
  // pixel threshold.
  // When the grabbed node is part of the lasso/group selection, drag the WHOLE
  // group: snapshot each selected node's start position on the first drag frame,
  // then translate every one (except the grabbed node, which force-graph moves
  // itself) by the same graph-space delta so the selection moves rigidly.
  const handleNodeDrag = useCallback(
    (node: ForceGraphNode, translate: { x: number; y: number }) => {
      const id = node.id != null ? String(node.id) : "";
      if (!selectedGroupSetRef.current.has(id)) return;
      if (!groupDragRef.current) {
        const positions = new Map<string, [number, number]>();
        for (const n of nodesRef.current) {
          const nid = n.id != null ? String(n.id) : "";
          if (!selectedGroupSetRef.current.has(nid)) continue;
          if (n.x == null || n.y == null) continue;
          // The grabbed node has already moved by ``translate``; back it out so
          // every start position is captured in the same pre-drag frame.
          positions.set(
            nid,
            nid === id ? [n.x - translate.x, n.y - translate.y] : [n.x, n.y],
          );
        }
        groupDragRef.current = { positions };
      }
      const snapshot = groupDragRef.current.positions;
      for (const n of nodesRef.current) {
        const nid = n.id != null ? String(n.id) : "";
        if (nid === id) continue;
        const start = snapshot.get(nid);
        if (!start) continue;
        moveNodeTo(n, start[0] + translate.x, start[1] + translate.y);
      }
    },
    [nodesRef, selectedGroupSetRef],
  );

  const handleNodeDragEnd = useCallback(
    (node: ForceGraphNode, translate?: { x: number; y: number }) => {
      pinNode(node);
      // A group-drag: pin every moved node and record the move for undo/redo,
      // then clear the snapshot. Skips the single-click recovery below.
      const groupDrag = groupDragRef.current;
      groupDragRef.current = null;
      if (groupDrag && translate && (translate.x !== 0 || translate.y !== 0)) {
        const before: Array<{ nodeId: string; position: [number, number] }> =
          [];
        const after: Array<{ nodeId: string; position: [number, number] }> = [];
        const dragged = node.id != null ? String(node.id) : "";
        for (const [nid, start] of groupDrag.positions) {
          before.push({ nodeId: nid, position: [start[0], start[1]] });
          after.push({
            nodeId: nid,
            position: [start[0] + translate.x, start[1] + translate.y],
          });
          // The grabbed node is pinned by force-graph + pinNode above; pin the
          // rest so the frozen layout keeps them at their new spot.
          if (nid !== dragged) {
            const moved = nodesRef.current.find(
              (n) => (n.id != null ? String(n.id) : "") === nid,
            );
            if (moved) pinNode(moved);
          }
        }
        onNodePositionsCommitRef.current?.(before, after);
        return;
      }
      const graphDist = translate ? Math.hypot(translate.x, translate.y) : 0;
      const k = graphRef.current?.zoom() ?? 1;
      const screenDist = graphDist * k;
      if (screenDist < CLICK_RECOVERY_THRESHOLD_PX && node.id != null) {
        onNodeClickRef.current?.(String(node.id));
        return;
      }
      const commit = buildSingleNodeDragPositionCommit(node, translate);
      if (commit)
        onNodePositionsCommitRef.current?.(commit.before, commit.after);
    },
    [onNodeClickRef, onNodePositionsCommitRef, nodesRef, graphRef],
  );

  return { handleEngineStop, handleNodeDrag, handleNodeDragEnd };
}
