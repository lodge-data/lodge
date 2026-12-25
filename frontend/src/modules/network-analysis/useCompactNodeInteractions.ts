import { useCallback, useEffect, useRef } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import { useLocatorTarget } from "@/modules/lineage/useLocatorTarget";
import type {
  ContextMenuState,
  NodeSummaryState,
  PickMode,
} from "./compact-ontology-pane-types";
import { focusWindowPatch, shouldLoadFocusWindow } from "./network-window";
import { validateId } from "./paneHandle";
import type { GraphNode, NetworkFilters } from "./types";
import type { NetworkData } from "./useNetworkData";
import { defineText } from "@/lib/i18n";
import { useI18n } from "@/lib/i18n";

interface UseCompactNodeInteractionsParams {
  pickMode: PickMode;
  projectId: string | null;
  nodes: GraphNode[];
  renderedNodeIds: ReadonlySet<string> | null;
  getNodeById: (nodeId: string) => GraphNode | undefined;
  pathSource: { id: string; label: string } | null;
  setPathSource: Dispatch<SetStateAction<{ id: string; label: string } | null>>;
  findPath: NetworkData["findPath"];
  loadGraph: NetworkData["loadGraph"];
  selectNode: NetworkData["selectNode"];
  clearSelection: NetworkData["clearSelection"];
  setContextMenu: Dispatch<SetStateAction<ContextMenuState | null>>;
  setSelectedNodeId: Dispatch<SetStateAction<string | null>>;
  setSelectedGroupNodeIds: Dispatch<SetStateAction<string[]>>;
  setLassoMode: Dispatch<SetStateAction<boolean>>;
  setLocatorSelectionKey: Dispatch<SetStateAction<string | null>>;
  setNodeSummary: Dispatch<SetStateAction<NodeSummaryState | null>>;
  /** Last pointerdown inside the pane, in client coordinates. The pane
   *  records it on the root element's capture phase; a node click that
   *  follows within the freshness window anchors the summary card there.
   *  Every canvas (binary GPU, GPU, force, geographic) and every in-pane
   *  entity list funnels through this without per-renderer plumbing. */
  lastPointerDownRef: MutableRefObject<{
    x: number;
    y: number;
    at: number;
  } | null>;
  /** Whether the detail side panel is currently showing an entity. While it
   *  is, node clicks keep navigating the panel (the operator opted into
   *  details); the summary card is the default only from a closed-panel
   *  state. Read through a ref so handleNodeClick keeps a stable identity. */
  detailPanelOpenRef: MutableRefObject<boolean>;
  /** Where a search pick opens the summary card, or null when the pick
   *  belongs in the detail side panel. A pane without a panel (app-workspace
   *  embeds) has no other surface to show the pick on. */
  searchPickCardAnchor?: () => { x: number; y: number } | null;
}

/** A pointerdown older than this cannot anchor a summary card. Node clicks
 *  always follow a pointerdown within one gesture (drag-recovery included);
 *  the window only guards against a future programmatic caller anchoring on
 *  a stale coordinate, which falls back to the detail-panel path instead. */
const SUMMARY_ANCHOR_FRESH_MS = 3_000;

export function useCompactNodeInteractions(
  params: UseCompactNodeInteractionsParams,
) {
  const { t: i18nT } = useI18n();
  const {
    pickMode,
    projectId,
    nodes,
    renderedNodeIds,
    getNodeById,
    pathSource,
    setPathSource,
    findPath,
    loadGraph,
    selectNode,
    clearSelection,
    setContextMenu,
    setSelectedNodeId,
    setSelectedGroupNodeIds,
    setLassoMode,
    setLocatorSelectionKey,
    setNodeSummary,
    lastPointerDownRef,
    detailPanelOpenRef,
    searchPickCardAnchor,
  } = params;

  const pickModeRef = useRef(pickMode);
  // Synchronous ref mirror, read from handleNodeClick without needing pickMode
  // in its dependency array (it must keep a stable identity). This idiom is
  // used unsuppressed elsewhere in the codebase (e.g. useNetworkData.ts)
  // where the lint rule's analysis doesn't surface it the way it does once
  // isolated in this smaller hook.
  // eslint-disable-next-line react-hooks/refs
  pickModeRef.current = pickMode;

  const loadFocusWindowIfMissing = useCallback(
    (nodeId: string) => {
      if (
        renderedNodeIds !== null &&
        shouldLoadFocusWindow(renderedNodeIds, nodeId)
      ) {
        void loadGraph(focusWindowPatch(nodeId));
      }
    },
    [loadGraph, renderedNodeIds],
  );

  const selectOrLoadNode = useCallback(
    (nodeId: string, loadMode: "if-missing" | "never") => {
      setContextMenu(null);
      setNodeSummary(null);
      setSelectedNodeId(nodeId);
      void selectNode(nodeId);
      if (loadMode === "if-missing") loadFocusWindowIfMissing(nodeId);
    },
    [
      loadFocusWindowIfMissing,
      selectNode,
      setContextMenu,
      setNodeSummary,
      setSelectedNodeId,
    ],
  );

  // Read through refs so the node-click handler keeps a stable identity
  // (it must not be recreated when path mode or the data hook churns).
  // Same synchronous-ref pattern as pickModeRef above.
  /** The summary card, from a click or a search pick alike. */
  const openSummaryCard = useCallback(
    (
      nodeId: string,
      anchor: { x: number; y: number },
      contextRows?: string[],
    ) => {
      setContextMenu(null);
      setSelectedNodeId(nodeId);
      setNodeSummary({ nodeId, x: anchor.x, y: anchor.y, contextRows });
    },
    [setContextMenu, setNodeSummary, setSelectedNodeId],
  );

  const pathSourceRef = useRef(pathSource);
  // eslint-disable-next-line react-hooks/refs
  pathSourceRef.current = pathSource;
  const findPathRef = useRef(findPath);
  // eslint-disable-next-line react-hooks/refs
  findPathRef.current = findPath;

  const handleNodeClick = useCallback(
    (id: string, contextRows?: string[]) => {
      // In pick mode, the node click completes the citation instead
      // of selecting the node in the detail panel. ``validateId``
      // enforces UUID shape (already used by the snapshot-command
      // path below) so we don't emit citations with malformed node
      // ids. ``pickModeRef`` keeps the callback identity stable
      // across URL changes — Sigma re-binds on identity churn and
      // that disrupts in-flight drags.
      const pm = pickModeRef.current;
      if (pm && validateId(id)) {
        void pm.completePick({ node_id: id });
        return;
      }
      // In path-target mode, clicking a node completes the path (the
      // search overlay's picker is the other way in). Read through refs
      // to keep this callback's identity stable.
      const ps = pathSourceRef.current;
      if (ps && validateId(id) && id !== ps.id) {
        setPathSource(null);
        void findPathRef.current(ps.id, id);
        return;
      }
      setLocatorSelectionKey(null);
      // Default click behavior: a compact summary card at the click point,
      // with "Open details" as the doorway into the side panel. Two cases
      // fall through to the panel directly: the panel is already showing an
      // entity (clicks then keep navigating it), and a caller without a
      // fresh pointer anchor (nothing on screen to anchor a card to).
      const anchor = lastPointerDownRef.current;
      if (
        anchor &&
        performance.now() - anchor.at < SUMMARY_ANCHOR_FRESH_MS &&
        !detailPanelOpenRef.current
      ) {
        openSummaryCard(id, anchor, contextRows);
        return;
      }
      selectOrLoadNode(id, "never");
    },
    [
      detailPanelOpenRef,
      lastPointerDownRef,
      openSummaryCard,
      selectOrLoadNode,
      setLocatorSelectionKey,
      setPathSource,
    ],
  );

  const handleNodeRightClick = useCallback(
    (id: string, event: MouseEvent) => {
      event.preventDefault();
      const node = getNodeById(id);
      if (node) {
        setNodeSummary(null);
        setContextMenu({
          x: event.clientX,
          y: event.clientY,
          nodeId: id,
          nodeLabel: node.label,
          nodeType: node.entity_type,
        });
      }
    },
    [getNodeById, setContextMenu, setNodeSummary],
  );

  const handleBackgroundClick = useCallback(() => {
    setLocatorSelectionKey(null);
    setNodeSummary(null);
    setSelectedNodeId(null);
    setSelectedGroupNodeIds([]);
    setLassoMode(false);
    clearSelection();
  }, [
    clearSelection,
    setLassoMode,
    setLocatorSelectionKey,
    setNodeSummary,
    setSelectedGroupNodeIds,
    setSelectedNodeId,
  ]);

  // Same gesture, same result: dismissing the locator banner clears exactly
  // what a background click clears. One callback, exported under both names,
  // so the next state this teardown must touch cannot be added to one copy
  // and missed in the other (MappingNetworkBody's twin pair already drifted
  // that way).
  const dismissLocatorSelection = handleBackgroundClick;

  // Node deep-link: when the pane mounts with ``?node=<uuid>`` in
  // the URL (typically a citation click-through), select it through
  // the same detail-panel path as a rendered node click. Windowed
  // graph loads mean the target may not be in ``nodes`` yet, so the
  // URL-driven path also asks the graph API for a centered slice
  // when the current rendered window does not contain the target.
  // Guarded by ``selectedFromLocatorRef`` so re-renders don't keep
  // re-selecting after the user navigates away.
  const locatorTarget = useLocatorTarget("network_workspace");
  const selectedFromLocatorRef = useRef<string | null>(null);
  useEffect(() => {
    if (!locatorTarget) return;
    const nodeId = locatorTarget.node_id;
    if (typeof nodeId !== "string" || !nodeId) return;
    // Validate UUID shape once more before calling into the API
    // pathway — defense in depth on top of the parse gate.
    if (!validateId(nodeId)) return;
    // Scope the dedup key by project id so cross-project navigation
    // with a coincidentally-identical node_id in the URL still
    // re-selects on the new project instead of being swallowed by
    // the prior project's selection. Mirrors the workspace-scoped
    // dedup in ``GeographicWorkspace``.
    const targetKey = `${projectId ?? ""}:${nodeId}`;
    if (selectedFromLocatorRef.current === targetKey) return;
    selectedFromLocatorRef.current = targetKey;
    setLocatorSelectionKey(targetKey);
    selectOrLoadNode(nodeId, "if-missing");
  }, [locatorTarget, selectOrLoadNode, projectId, setLocatorSelectionKey]);

  const handleFilterChange = useCallback(
    (partial: Partial<NetworkFilters>) => {
      loadGraph(partial);
    },
    [loadGraph],
  );

  const handleExploreAround = useCallback(
    async (entityId: string) => {
      await loadGraph({ center_entity_ids: [entityId], hops: 1 });
    },
    [loadGraph],
  );

  const handleExpandByRelType = useCallback(
    (entityId: string, relType: string) => {
      loadGraph({
        center_entity_ids: [entityId],
        relationship_types: [relType],
        hops: 1,
      });
    },
    [loadGraph],
  );

  // Entering path mode from the detail panel: the current node becomes the
  // path source and the search overlay switches to "pick a target". The
  // actual lookup runs once the user picks the destination.
  const handleFindPath = useCallback(
    (fromId: string) => {
      const node = nodes.find((n) => n.id === fromId);
      setPathSource({
        id: fromId,
        label: node?.label ?? i18nT(defineText("selected node")),
      });
    },
    [i18nT, nodes, setPathSource],
  );

  const handleSearchPick = useCallback(
    (id: string, loadMode: "if-missing" | "never" = "if-missing") => {
      const anchor = searchPickCardAnchor?.();
      if (!anchor) {
        selectOrLoadNode(id, loadMode);
        return;
      }
      setLocatorSelectionKey(null);
      openSummaryCard(id, anchor);
      if (loadMode === "if-missing") loadFocusWindowIfMissing(id);
    },
    [
      loadFocusWindowIfMissing,
      openSummaryCard,
      searchPickCardAnchor,
      selectOrLoadNode,
      setLocatorSelectionKey,
    ],
  );

  const handlePathTarget = useCallback(
    (targetId: string) => {
      if (!pathSource) return;
      findPath(pathSource.id, targetId);
      setPathSource(null);
    },
    [findPath, pathSource, setPathSource],
  );

  const handleCancelPath = useCallback(
    () => setPathSource(null),
    [setPathSource],
  );

  return {
    selectOrLoadNode,
    handleNodeClick,
    handleNodeRightClick,
    handleBackgroundClick,
    dismissLocatorSelection,
    handleFilterChange,
    handleExploreAround,
    handleExpandByRelType,
    handleFindPath,
    handleSearchPick,
    handlePathTarget,
    handleCancelPath,
  };
}
