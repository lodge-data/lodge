import { NetworkAnalysisProgress } from "./NetworkAnalysisProgress";
import { NodeCardPrefetch } from "./NodeCardPrefetch";
import { useCallback, useContext, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useParams } from "react-router-dom";
import { useActiveProject } from "@/hooks/useActiveProject";
import { ProjectBranchContext } from "@/modules/branches/ProjectBranchContext";
import { usePickMode } from "@/modules/lineage/usePickMode";
import type { NetworkRenderStats } from "./BinaryGpuNetworkCanvas";
import { CenteredSpinner } from "./CenteredSpinner";
import { NodeSummaryPopover } from "./NodeSummaryPopover";
import {
  parseNodeSummaryCardOptions,
  summaryCardEnabled,
  type NodeSummaryCardConfig,
  type NodeSummaryCardOptions,
} from "./nodeSummaryCard";
import { useEntityTypeCards } from "./useEntityTypeCards";
import { useProjectEntitlements } from "@/hooks/useProjectEntitlements";
import { apiFetch } from "@/api/client";
import type {
  ContextMenuState,
  FocusTunnelMode,
  NodeSummaryState,
  GraphUiSnapshot,
} from "./compact-ontology-pane-types";
import { CompactOntologyDetailPortals } from "./CompactOntologyDetailPortals";
import { CompactOntologyControlPortals } from "./CompactOntologyControlPortals";
import { NetworkLayerSelect } from "./NetworkLayerSelect";
import { CompactOntologyHeaderTools } from "./CompactOntologyHeaderTools";
import { CompactOntologyStatusOverlays } from "./CompactOntologyStatusOverlays";
import { GeographicNetworkCanvas } from "./geo/GeographicNetworkCanvas";
import { useGeoEntityIcons } from "./geo/useGeoEntityIcons";
import { useGeoActionableEntityIds } from "./geo/useGeoActionRings";
import type { GeoViewportBounds } from "./geo/geoCoordinates";
import { useGeoAnnotations } from "./geo/annotations/useGeoAnnotations";
import type { GeoAnnotation } from "./geo/annotations/types";
import { useGeoInvestigationState } from "./geo/useGeoInvestigationState";
import {
  type GeoFocusLocation,
  useGeoSearchFocus,
} from "./geo/useGeoSearchFocus";
import { useGeoDrawing } from "./geo/drawing/useGeoDrawing";
import type { SpaceTimeResult } from "./geo/region/spaceTimeSearchApi";
import { useRegionSelect } from "./geo/region/useRegionSelect";
import { CompactPaneSearch } from "./CompactPaneSearch";
import { LocatorSelectionBanner } from "./LocatorSelectionBanner";
import { NetworkCanvas } from "./NetworkCanvas";
import { NetworkGraphBottomControls } from "./NetworkGraphBottomControls";
import { RelationalEmptyState } from "./RelationalEmptyState";
import { useGraphUndoShortcuts } from "./networkGraphShortcuts";
import { type NetworkPaneHandleRef } from "./paneHandle";
import { viewModeCapabilities } from "./networkViewMode";
import { useNetworkPaneViewMode } from "./paneViewModeContext";
import type { NetworkCanvasGroupAction, ShapeMode } from "./types";
import { useCanvasCommandHandle } from "./useCanvasCommandHandle";
import { useCanvasGroupActions } from "./useCanvasGroupActions";
import { useCompactGraphLoading } from "./useCompactGraphLoading";
import { useCompactGraphNodes } from "./useCompactGraphNodes";
import { visibleSubsetSignature } from "./network-fit";
import { useCompactNodeInteractions } from "./useCompactNodeInteractions";
import { useColorProperties } from "./useColorProperties";
import {
} from "./geo/geoTemporal";
import {
  buildColorLegendModel,
  type ColorLegendModel,
} from "./colorLegendModel";
import { useCompactPaneReset } from "./useCompactPaneReset";
import { useGraphSnapshots } from "./useGraphSnapshots";
import { useNetworkData } from "./useNetworkData";
import type { NetworkFilters } from "./types";
import { restoredSizeMetric } from "./nodeSize";
import type { GeoTemporalControllerState } from "./geo/useGeoTemporalController";
import {
  useGeoAlerts,
  type GeoAlert,
  type GeoAlertOnMap,
} from "./geo/useGeoAlerts";
import { useGeoOperationalMapLive } from "./geo/useGeoOperationalMapLive";
import { useNetworkTimeline } from "./useNetworkTimeline";
import { useAssetCitations } from "@/modules/lineage/useAssetCitations";
import {
  entityMediaCitations,
  entityMediaKind,
  entityMediaUrl,
  operationalMediaMetadata,
} from "./entityMedia";
import type { GeoImageryFrame } from "./geo/geoImageryLayer";
import { useGeoContextTimeline } from "./geo/useGeoContextTimeline";
import { useGeoTimelineControls } from "./geo/useGeoTimelineControls";
import {
  GeoMapContextMenuPortal,
  type GeoMapContextMenuState,
} from "./GeoMapContextMenuPortal";
import type { GeoContextTarget } from "./geo/geoContextTarget";
import { GeoSiteModelDialog } from "./geo/GeoSiteModelDialog";
import { useGeoSiteModelPreview } from "./geo/useGeoSiteModelPreview";
import {
  DEFAULT_NETWORK_PANE_VISIBILITY,
  type NetworkPaneVisibility,
} from "./networkPaneVisibility";
import { defineSourceText, useI18n } from "@/lib/i18n";

interface CompactOntologyPaneProps {
  filterSlot?: HTMLElement | null;
  legendSlot?: HTMLElement | null;
  regionSlot?: HTMLElement | null;
  detailSlot?: HTMLElement | null;
  headerToolsSlot?: HTMLElement | null;
  /** The header slot the search field lives in; without one (a host with no
   *  header row) the field floats over the canvas as before. */
  headerSearchSlot?: HTMLElement | null;
  isActive?: boolean;
  handleRef?: NetworkPaneHandleRef;
  initialState?: Record<string, unknown> | null;
  visibility?: NetworkPaneVisibility;
  /** Shown inside an app, to people who cannot configure this deployment. */
  embedded?: boolean;
  temporal: GeoTemporalControllerState;
  /** Author customization for the node summary card. When absent, pane
   *  settings may still carry the same JSON under ``initialState.card``. */
  summaryCard?: NodeSummaryCardOptions | null;
  /** Receiver for the summary card's ``action`` links (app embeds route
   *  these to their own pages). Absent everywhere else. */
  onCardLink?: (action: string, entityId: string) => void;
  /** Opens an entity's page for a card; embeds route it through their host. */
  onOpenEntityPage?: (entityId: string) => void;
}

/**
 * Ontology-graph renderer used inside a multi-graph grid cell. Each
 * pane owns its own ``useNetworkData`` instance — filter changes are
 * isolated because they only touch the active pane's hook.
 *
 * Entity detail panel and context menu are portalled to shared slots
 * on the right side of the multi-graph grid.
 *
 * The pane renders in whichever coordinate space its view mode names: the
 * relational canvas over the force layout, or the geographic canvas over the
 * same projection's lon/lat sidecar. Only the canvas and the data hook's
 * space differ. Everything else here — filters, selection, the detail portal,
 * the context menu, the header tools, undo — is shared, because a pane on a
 * map is the same pane.
 */
export function CompactOntologyPane({
  filterSlot,
  legendSlot,
  regionSlot,
  detailSlot,
  headerToolsSlot,
  headerSearchSlot = null,
  isActive = false,
  handleRef,
  initialState,
  visibility = DEFAULT_NETWORK_PANE_VISIBILITY,
  embedded = false,
  temporal: geographicTemporal,
  summaryCard,
  onCardLink,
  onOpenEntityPage,
}: CompactOntologyPaneProps) {
  const { t: i18nT } = useI18n();
  const { activeProjectId } = useActiveProject();
  const initialFilters = useMemo<Partial<NetworkFilters> | undefined>(() => {
    const raw = initialState?.filters;
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return undefined;
    const candidate = raw as Partial<NetworkFilters>;
    // Old snapshots and existing apps persisted the singular string
    // field; both spellings restore, the array winning when present.
    // Non-string elements (a corrupted snapshot) are dropped rather than
    // serialized into a request the backend would 422 on every load.
    const legacyCenter = (candidate as { center_entity_id?: unknown })
      .center_entity_id;
    const rawRestoredCenters = Array.isArray(candidate.center_entity_ids)
      ? candidate.center_entity_ids.filter(
          (value): value is string => typeof value === "string",
        )
      : typeof legacyCenter === "string"
        ? [legacyCenter]
        : undefined;
    // Canonical form (sorted, deduped), matching the command path, so a
    // restored [b, a] compares equal to a later [a, b] patch.
    const restoredCenters = rawRestoredCenters
      ? Array.from(new Set(rawRestoredCenters)).sort()
      : undefined;
    return {
      ...(["world", "operational", "all"].includes(candidate.layer ?? "") ? { layer: candidate.layer } : {}),
      ...(Array.isArray(candidate.entity_types)
        ? {
            entity_types: candidate.entity_types.filter(
              (value): value is string => typeof value === "string",
            ),
          }
        : {}),
      ...(Array.isArray(candidate.relationship_types)
        ? {
            relationship_types: candidate.relationship_types.filter(
              (value): value is string => typeof value === "string",
            ),
          }
        : {}),
      ...(typeof candidate.min_mention_count === "number"
        ? { min_mention_count: candidate.min_mention_count }
        : {}),
      ...(typeof candidate.max_nodes === "number"
        ? { max_nodes: candidate.max_nodes }
        : {}),
      ...(restoredCenters ? { center_entity_ids: restoredCenters } : {}),
      ...(typeof candidate.hops === "number" ? { hops: candidate.hops } : {}),
      ...(candidate.property_filters &&
      typeof candidate.property_filters === "object" &&
      !Array.isArray(candidate.property_filters)
        ? { property_filters: candidate.property_filters }
        : {}),
    };
  }, [initialState]);
  // Pick-mode consumer. The cited asset is the network workspace
  // itself, identified by the route's workspaceId. ``useParams``
  // reads it from the path (``/projects/<p>/network/workspaces/<id>``);
  // the hook is a no-op without it.
  const { projectId: routeProjectId, workspaceId } = useParams<{
    projectId?: string;
    workspaceId?: string;
  }>();
  // The URL is the canonical scope of this pane. A stale global active-project
  // context must not route the pane through another project's camera, bounds,
  // or entity filters while the operator is visibly on this project.
  const projectId = routeProjectId ?? activeProjectId ?? null;
  const branchContext = useContext(ProjectBranchContext);
  const pickMode = usePickMode("network_workspace", workspaceId);
  const view = useNetworkPaneViewMode();
  const geographic = view === "geographic";
  // Targets inside the shared surfaces for the geographic canvas's own chrome.
  // The canvas owns the placement counts, the evidence legend and the camera,
  // so it portals them itself; the pane only says where.
  const [geoChromeSlot, setGeoChromeSlot] = useState<HTMLDivElement | null>(
    null,
  );
  const [geoHeaderSlot, setGeoHeaderSlot] = useState<HTMLDivElement | null>(
    null,
  );
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);
  const [geoFocusLocation, setGeoFocusLocation] =
    useState<GeoFocusLocation | null>(null);
  const [locatorSelectionKey, setLocatorSelectionKey] = useState<string | null>(
    null,
  );
  const [contextMenu, setContextMenu] = useState<ContextMenuState | null>(null);
  const [nodeSummary, setNodeSummary] = useState<NodeSummaryState | null>(null);
  // Last pointerdown inside the pane, recorded on the root element's capture
  // phase. Every canvas click funnels through it, so the summary card can
  // anchor at the click point without threading coordinates through each
  // renderer's pick pipeline (binary GPU, GPU, force, geographic).
  const lastPointerDownRef = useRef<{
    x: number;
    y: number;
    at: number;
  } | null>(null);
  const detailPanelOpenRef = useRef(false);
  const hasDetailPanel = Boolean(detailSlot) && visibility.inspector;
  // Held as state so the portalled summary card can clamp to the pane rather
  // than the viewport.
  const [paneRootElement, setPaneRootElement] =
    useState<HTMLDivElement | null>(null);
  // A search pick on the map flies the node to the pane's centre, so that is
  // where its card opens. Only where no side panel can take the pick.
  const searchPickCardAnchor = useCallback(() => {
    if (view !== "geographic" || hasDetailPanel) return null;
    const rect = paneRootElement?.getBoundingClientRect();
    return rect
      ? { x: rect.left + rect.width / 2, y: rect.top + rect.height / 2 }
      : null;
  }, [hasDetailPanel, paneRootElement, view]);
  // The embed passes parsed options; workspace pane settings may colocate the
  // same JSON under ``card``. The prop wins because it is the deliberate one.
  const summaryCardOptions = useMemo(
    () => summaryCard ?? parseNodeSummaryCardOptions(initialState?.card),
    [initialState, summaryCard],
  );
  // Per-type templates from the ontology, plus whether this operator may edit
  // them in place on the card. In app embeds both reads are refused by the
  // frame bridge, so templates fall back to empty and the pencil never shows.
  const entityTypeCards = useEntityTypeCards(projectId);
  const entitlements = useProjectEntitlements(projectId);
  const canEditCard = entitlements.has("ontology.schema.write");
  const handleSaveTypeCard = useCallback(
    async (entityType: string, config: NodeSummaryCardConfig | null) => {
      const entry = entityTypeCards.byType.get(entityType);
      if (!entry || !projectId) {
        throw new Error("Entity type is not editable here.");
      }
      const params = new URLSearchParams({ project_id: projectId });
      await apiFetch(`/admin/entity-types/${entry.typeId}?${params}`, {
        method: "PATCH",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(
          config
            ? { summary_card: config }
            : { clear_fields: ["summary_card"] },
        ),
      });
      entityTypeCards.refresh();
    },
    [entityTypeCards, projectId],
  );
  const [geoMapContextMenu, setGeoMapContextMenu] =
    useState<GeoMapContextMenuState | null>(null);
  const [hiddenNodes, setHiddenNodes] = useState<Set<string>>(new Set());
  const [showIsolatedNodes, setShowIsolatedNodes] = useState(true);
  // Names on by default: the declutter keeps them legible at every zoom, so
  // there is no longer a density reason to start without them.
  const [showLabels, setShowLabels] = useState(true);
  // ...except on the MAP, where they are off by default, because the basemap
  // already names the world. A vector basemap draws real place names in screen
  // space, and a facility name stacked over them is a second, louder label
  // layer competing with the one that was designed. The dots carry the data
  // and the detail panel carries the name; the toggle is still here for
  // someone who wants every facility named at once.
  const investigation = useGeoInvestigationState(initialState);
  const setGeoAllTime = investigation.setAllTime;
  const selectedCitations = useAssetCitations("entity", selectedNodeId);
  const imageryFrames = useMemo<GeoImageryFrame[]>(() => {
    if (!projectId || !selectedCitations.citations) return [];
    return entityMediaCitations(selectedCitations.citations)
      .filter((citation) => entityMediaKind(citation) === "image")
      .map((citation) => ({
        id: citation.other_id,
        name: citation.other_name ?? defineSourceText("Entity imagery"),
        url: entityMediaUrl(projectId, citation.other_id),
        metadata: operationalMediaMetadata(citation),
        mediaKind: entityMediaKind(citation),
      }));
  }, [projectId, selectedCitations.citations]);
  // How the geographic view draws its entities. Pane-level, alongside the other
  // view choices, because the canvas below is mounted only in the geographic
  // view: held there, a trip to the relational view and back would silently
  // return the operator to points after they had chosen clusters or a density
  // surface.

  const [shapeMode, setShapeMode] = useState<ShapeMode>("none");
  const [lassoMode, setLassoMode] = useState(false);
  // The map style dialog: ground cartography and place names, geographic only.
  const [mapStyleOpen, setMapStyleOpen] = useState(false);
  const [selectedGroupNodeIds, setSelectedGroupNodeIds] = useState<string[]>(
    [],
  );
  const [graphUndoHistory, setGraphUndoHistory] = useState<GraphUiSnapshot[]>(
    [],
  );
  const [graphRedoHistory, setGraphRedoHistory] = useState<GraphUiSnapshot[]>(
    [],
  );
  const [focusTunnelMode, setFocusTunnelMode] =
    useState<FocusTunnelMode>("off");
  const [canvasGroupAction, setCanvasGroupAction] =
    useState<NetworkCanvasGroupAction | null>(null);
  const [, setCanvasLayoutDirty] = useState(false);
  const [renderStats, setRenderStats] = useState<NetworkRenderStats | null>(
    null,
  );
  const canvasPositionByIdRef = useRef<Map<string, [number, number]>>(
    new Map(),
  );
  const canvasActionIdRef = useRef(0);
  const nextCanvasActionId = useCallback(() => {
    canvasActionIdRef.current += 1;
    return canvasActionIdRef.current;
  }, []);
  const typePresentation = useGeoEntityIcons({
    projectId: projectId ?? "",
    enabled: Boolean(projectId),
    scopeKey: branchContext?.projectId === projectId
      ? branchContext.activeEnvironment?.id ?? "main"
      : "main",
    refreshToken: Math.floor(geographicTemporal.liveRevision / 6),
  });
  // When set, the search overlay is picking a shortest-path target whose
  // source is this entity (set from the detail panel's "Path" action).
  const [pathSource, setPathSource] = useState<{
    id: string;
    label: string;
  } | null>(null);
  const {
    nodes,
    edges,
    binaryGraph,
    meta,
    filterMeta,
    filters,
    highlightedPath,
    highlightedNodeIds,
    searchResults,
    sizeMetric,
    colorMode,
    colorSelection,
    pathOnly,
    canShowPathOnly,
    loading,
    loadingFullProjection,
    projectionPreparing,
    geoWindowPending,
    projectionRecomputing,
    error,
    fitToken,
    loadGraph,
    loadFullProjection,
    loadViewport,
    selectNode,
    clearSelection,
    selectedNode,
    selectedNodeLoading,
    searchEntities,
    findPath,
    highlightPath,
    highlightNodes,
    includeSubgraph,
    clearPath,
    clearNodeHighlights,
    refitGraph,
    setPathOnlyView,
    recomputeProjection,
    retryGeoArtifactBuild,
    updateSizeMetric,
    updateColorMode,
    updateColorSelection,
    typeColorMap,
    loadGeoWindow,
  } = useNetworkData(projectId, initialFilters, {
    // What the view mode implies, read from the record that states it, so the
    // pane cannot request one space while the canvas is drawing the other.
    space: viewModeCapabilities(view).space ?? "projection",
    initialSizeMetric: restoredSizeMetric(initialState) ?? undefined,
    entityTypeColors: typePresentation.colors,
  });
  // Synchronous ref mirror (same idiom as pickModeRef in
  // useCompactNodeInteractions): the node-click handler must keep a stable
  // identity but route to the side panel while it is already showing an
  // entity, and to the summary card otherwise.
  detailPanelOpenRef.current =
    hasDetailPanel && isActive && Boolean(selectedNode || selectedNodeLoading);
  const relationalTemporal = useNetworkTimeline(binaryGraph, edges, {
    playheadEpochSeconds: geographicTemporal.selection.playheadEpochSeconds,
    setPlayhead: geographicTemporal.setPlayhead,
  });
  // A replayed timestamp is evidence, never an editable operating state.
  // Action discovery and execution are available only while following live
  // updates.
  const canUseGeoActions = geographicTemporal.live;
  const geoActionTargets = useGeoActionableEntityIds({
    projectId: projectId ?? "",
    graph: geographic ? binaryGraph : null,
    live: geographic && geographicTemporal.live,
    refreshToken: geographicTemporal.liveRevision,
  });
  const geoIncidents = useGeoAlerts({
    projectId: projectId ?? "",
    enabled: geographic,
    startEpochSeconds: geographicTemporal.selection.startEpochSeconds,
    endEpochSeconds: geographicTemporal.selection.endEpochSeconds,
  });
  const refreshGeoIncidents = geoIncidents.refresh;
  const resetGeoTemporalWindow = geographicTemporal.resetWindow;

  const {
    graphWindow,
    projection,
    renderer,
    graphNodeCount,
    graphEdgeCount,
    fullProjectionLoaded,
    handleViewportChange,
    handleRenderStatsChange,
    projectionBusy,
    projectionLabel,
    projectionTone,
    windowStatusTitle,
  } = useCompactGraphLoading({
    projectId,
    binaryGraph,
    nodes,
    edges,
    meta,
    filters,
    shapeMode,
    pathOnly,
    loading,
    loadingFullProjection,
    projectionPreparing,
    projectionRecomputing,
    error,
    loadGraph,
    loadFullProjection,
    loadViewport,
    renderStats,
    setRenderStats,
  });

  const {
    renderedNodeIds,
    actionNodeIds,
    actionNodeSet,
    hasActionTarget,
    getNodeById,
    getNeighbors,
    hiddenNodeIdsExcept,
    hiddenIds,
    isolatedNodeCount,
  } = useCompactGraphNodes({
    nodes,
    edges,
    binaryGraph,
    selectedGroupNodeIds,
    selectedNodeId,
    fullProjectionLoaded,
    graphNodeCount,
    focusTunnelMode,
    highlightedPath,
    hiddenNodes,
    showIsolatedNodes,
    alwaysVisibleNodeIds: geoActionTargets.entityIds,
  });

  /**
   * Refit the camera when the DRAWN SET changes, not when the node array does.
   *
   * The canvas deliberately fits only on a fit token or its first real size,
   * because viewport streaming swaps ``nodes`` constantly and recentring on
   * that would yank the camera mid-pan. But that also meant narrowing to a
   * subset never reframed: the camera stayed on the whole graph's extent, so
   * a few hundred surviving nodes showed as one dot and an edge leaving the
   * screen.
   *
   * Keyed on a signature of the things an OPERATOR changes -- the filters, the
   * isolated-node toggle, how many nodes the filters leave -- and never on
   * node identity, so streaming cannot reach it. It bumps the same fit token
   * the explicit "fit graph" action uses rather than adding a second path
   * into the camera.
   */
  const subsetSignature = useMemo(
    () =>
      visibleSubsetSignature({
        minMentionCount: filters.min_mention_count,
        entityTypes: filters.entity_types ?? [],
        relationshipTypes: filters.relationship_types ?? [],
        showIsolatedNodes,
        hiddenCount: hiddenIds.size,
      }),
    [
      filters.entity_types,
      filters.min_mention_count,
      filters.relationship_types,
      hiddenIds.size,
      showIsolatedNodes,
    ],
  );
  const lastSubsetSignatureRef = useRef<string | null>(null);
  useEffect(() => {
    // Skipped on the first run: the canvas already fits on its own initial
    // load, and refitting again would fight it.
    if (lastSubsetSignatureRef.current === null) {
      lastSubsetSignatureRef.current = subsetSignature;
      return;
    }
    if (lastSubsetSignatureRef.current === subsetSignature) return;
    lastSubsetSignatureRef.current = subsetSignature;
    refitGraph();
  }, [refitGraph, subsetSignature]);

  const {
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
  } = useCompactNodeInteractions({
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
  });

  const {
    recordGraphChange,
    handleUndoGraphChange,
    handleRedoGraphChange,
    handleNodePositionsCommit,
    handleTogglePathOnly,
    handleClearPath,
    handleToggleFocusTunnel,
  } = useGraphSnapshots({
    getNodeById,
    canvasPositionByIdRef,
    hiddenNodes,
    selectedNodeId,
    focusTunnelMode,
    pathOnly,
    highlightedPath,
    highlightedNodeIds,
    setHiddenNodes,
    setSelectedGroupNodeIds,
    setSelectedNodeId,
    setFocusTunnelMode,
    setPathSource,
    setCanvasGroupAction,
    setGraphUndoHistory,
    setGraphRedoHistory,
    nextCanvasActionId,
    selectNode,
    clearSelection,
    clearPath,
    clearNodeHighlights,
    highlightPath,
    highlightNodes,
    setPathOnlyView,
  });

  const {
    handleGroupSelectionChange,
    runCanvasGroupAction,
    handleHideGroup,
    handleIsolateGroup,
    handleExpandGroup,
  } = useCanvasGroupActions({
    actionNodeIds,
    actionNodeSet,
    selectedNodeId,
    setSelectedGroupNodeIds,
    setSelectedNodeId,
    setHiddenNodes,
    setCanvasGroupAction,
    recordGraphChange,
    nextCanvasActionId,
    clearSelection,
    hiddenNodeIdsExcept,
    getNeighbors,
  });

  const handleToggleLassoMode = useCallback(() => {
    setLassoMode((current) => !current);
  }, []);

  // --- geographic pane -----------------------------------------------------
  // Drawn regions live in pane state so they survive a camera move and a
  // re-render; the drawing hook owns only the in-flight gesture.
  const drawnZones = investigation.zones;
  const setDrawnZones = investigation.setZones;
  // A zone toggled on as a filter narrows the pane to what is inside it. The
  // ids only exist once the server answers, so the intent is carried to the
  // result rather than applied at click time.
  const isolateOnRegionResultRef = useRef(false);
  const handleRegionEntities = useCallback(
    (entityIds: string[]) => {
      setSelectedGroupNodeIds(entityIds);
      if (!isolateOnRegionResultRef.current) return;
      isolateOnRegionResultRef.current = false;
      setHiddenNodes(
        entityIds.length > 0
          ? hiddenNodeIdsExcept(new Set(entityIds))
          : new Set<string>(),
      );
    },
    [hiddenNodeIdsExcept],
  );
  const regionSelect = useRegionSelect({
    projectId: projectId ?? "",
    entityTypes: filters.entity_types,
    minMentionCount: filters.min_mention_count,
    propertyFilters: filters.property_filters,
    onEntitiesSelected: handleRegionEntities,
  });
  const focusAnnotation = useCallback((annotation: GeoAnnotation) => {
    const geometry = annotation.geometry;
    const points =
      geometry.type === "Point"
        ? [geometry.coordinates]
        : geometry.type === "LineString"
          ? geometry.coordinates
          : (geometry.coordinates[0] ?? []);
    if (!points.length) return;
    const [longitude, latitude] = points.reduce(
      (sum, point) => [sum[0] + point[0], sum[1] + point[1]],
      [0, 0],
    );
    setGeoFocusLocation({
      longitude: longitude / points.length,
      latitude: latitude / points.length,
      token: Date.now(),
    });
  }, []);
  const annotations = useGeoAnnotations({
    annotations: investigation.annotations,
    onChange: investigation.setAnnotations,
    onSelect: focusAnnotation,
  });
  const drawing = useGeoDrawing({
    zones: drawnZones,
    onZonesChange: setDrawnZones,
    // Closing a region runs its select immediately: the analyst drew it to
    // ask what is inside, and making them press a second button to find out
    // is the same answer one click later.
    onZoneCommitted: regionSelect.run,
    onZoneSelected: annotations.clearSelection,
    disabled: !geographic,
  });
  const setEditingZoneId = drawing.setEditingZoneId;
  const setDrawingMode = drawing.setMode;
  const undoMarkup = investigation.undoMarkup;
  const redoMarkup = investigation.redoMarkup;
  useEffect(() => {
    if (!annotations.selectedId) return;
    setEditingZoneId(null);
    setDrawingMode("pan");
  }, [annotations.selectedId, setDrawingMode, setEditingZoneId]);
  useEffect(() => {
    if (!geographic) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.isContentEditable ||
          target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT")
      )
        return;
      if (!(event.metaKey || event.ctrlKey) || event.key.toLowerCase() !== "z")
        return;
      if (event.shiftKey) redoMarkup();
      else undoMarkup();
      event.preventDefault();
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [geographic, redoMarkup, undoMarkup]);
  const handleSearchPickWithMapFocus = useGeoSearchFocus({
    enabled: geographic,
    graph: binaryGraph,
    results: searchResults,
    entityTypes: filters.entity_types,
    onPick: handleSearchPick,
    onFocus: setGeoFocusLocation,
  });
  const handleToggleZoneFilter = useCallback(
    (zoneId: string) => {
      const zone = drawnZones.find((candidate) => candidate.id === zoneId);
      drawing.toggleZone(zoneId);
      if (!zone) return;
      if (zone.use_as_filter) {
        // Was filtering, now is not: give the pane back everything it hid.
        isolateOnRegionResultRef.current = false;
        setHiddenNodes(new Set<string>());
        regionSelect.clear();
        return;
      }
      isolateOnRegionResultRef.current = true;
      regionSelect.run(zone);
    },
    [drawing, drawnZones, regionSelect],
  );
  const handleRegionIsolate = useCallback(
    (entityIds: string[]) => {
      recordGraphChange();
      setSelectedGroupNodeIds(entityIds);
      setHiddenNodes(hiddenNodeIdsExcept(new Set(entityIds)));
    },
    [hiddenNodeIdsExcept, recordGraphChange],
  );
  const handleGeoViewportChange = useCallback(
    (bounds: GeoViewportBounds) => {
      void loadGeoWindow({
        minX: bounds.minLon,
        minY: bounds.minLat,
        maxX: bounds.maxLon,
        maxY: bounds.maxLat,
      });
    },
    [loadGeoWindow],
  );
  const operationalMapLiveStatus = useGeoOperationalMapLive({
    projectId: projectId ?? "",
    enabled: geographic,
    temporal: geographicTemporal,
    refreshObjects: loadGraph,
    refreshIncidents: refreshGeoIncidents,
  });
  const geoHighlightedNodeIds = useMemo(
    () =>
      selectedGroupNodeIds.length > 0
        ? [...new Set([...highlightedNodeIds, ...selectedGroupNodeIds])]
        : highlightedNodeIds,
    [highlightedNodeIds, selectedGroupNodeIds],
  );
  const handleGeoSelectNode = useCallback(
    (entityId: string | null, contextRows?: string[]) => {
      if (entityId) {
        handleNodeClick(entityId, contextRows);
        return;
      }
      handleBackgroundClick();
      // Deselecting also retires the camera's last "go here": a focus kept
      // alive past its selection replays on the next map rebuild and flies
      // the operator back to an entity they dismissed.
      setGeoFocusLocation(null);
    },
    [handleBackgroundClick, handleNodeClick],
  );
  const handleGeoMapContextMenu = useCallback(
    (target: GeoContextTarget, position: { x: number; y: number }) => {
      if (target.kind !== "entity") {
        setContextMenu(null);
        setGeoMapContextMenu({ target, ...position });
        return;
      }
      const entityId = target.entityId;
      const node = getNodeById(entityId);
      setGeoMapContextMenu(null);
      setContextMenu({
        ...position,
        nodeId: entityId,
        nodeLabel: node?.label ?? entityId,
        nodeType: node?.entity_type ?? "entity",
      });
    },
    [getNodeById],
  );
  const siteModelPreview = useGeoSiteModelPreview(projectId, binaryGraph);
  const geoContextTimeline = useGeoContextTimeline({
    projectId,
    entityId: selectedNodeId,
    temporal: geographicTemporal.selection,
    imageryFrames,
    refreshToken: geographicTemporal.liveRevision,
    graph: binaryGraph,
    onPlayhead: (epochSeconds: number) => {
      setGeoAllTime(false);
      geographicTemporal.setPlayhead(epochSeconds);
    },
    onSelectEntity: handleNodeClick,
    onFocus: setGeoFocusLocation,
  });
  const handleSelectIncident = useCallback(
    (incident: GeoAlert) => {
      if (incident.entity_id) handleGeoSelectNode(incident.entity_id);
      if ("longitude" in incident && "latitude" in incident) {
        const onMap = incident as GeoAlertOnMap;
        setGeoFocusLocation({
          longitude: onMap.longitude,
          latitude: onMap.latitude,
          token: Date.now(),
        });
      }
    },
    [handleGeoSelectNode],
  );
  const handleSelectSpaceTimeResult = useCallback(
    (result: SpaceTimeResult) => {
      const firstVisit = result.intervals[0];
      if (firstVisit) {
        const visitStart = Date.parse(firstVisit.start) / 1_000;
        if (Number.isFinite(visitStart)) {
          geographicTemporal.setPlayhead(visitStart);
        }
        if (firstVisit.focus) {
          setGeoFocusLocation({ ...firstVisit.focus, token: Date.now() });
        }
      }
      handleGeoSelectNode(result.entity_id);
    },
    [geographicTemporal, handleGeoSelectNode],
  );

  /** Resolving a focus is NOT "read node.x as a longitude".
   *
   *  The packed graph is packed in projection space OR lnglat space, and the
   *  format module says outright that a reader which guesses eventually
   *  guesses wrong, with force-layout coordinates drawn as longitudes on a
   *  basemap. ``useGeoSearchFocus`` already carries that guard, the lnglat
   *  conversion, and the retry that lands the camera once a graph that did
   *  not yet hold the node arrives, which is exactly the case a row clicked
   *  outside the loaded window produces.
   *
   *  Selection is deliberately not this instance's job: the command selects
   *  and LOADS first, because a focus on an entity the window never loaded
   *  can otherwise resolve to nothing forever. */
  const focusPickIsHandledByCaller = useCallback(() => {}, []);
  const focusEntityInMap = useGeoSearchFocus({
    enabled: geographic,
    graph: binaryGraph,
    onPick: focusPickIsHandledByCaller,
    onFocus: setGeoFocusLocation,
  });

  /** Go to where and when an entity is, for a row clicked in a list beside
   *  the map.
   *
   *  The pane already did this for an incident and for a space-time result;
   *  nothing exposed it to the command surface, so an app that listed rows
   *  beside the map could select an entity and the map would not move. A
   *  highlight on an off-screen mark is indistinguishable from nothing
   *  happening, which is what it was reported as.
   *
   *  Time is conditional on purpose: in All time the entity is already
   *  visible, so the operator's mode is left alone, and only a playhead that
   *  sits outside the entity's valid window is moved. Centring the camera on
   *  a spot where the clicked thing is not drawn would be the same "clicking
   *  does nothing" bug wearing a different hat. */
  const handleFocusEntity = useCallback(
    (entityId: string) => {
      focusEntityInMap(entityId);
      if (investigation.allTime) return;
      const node = getNodeById(entityId);
      if (!node) return;
      const from = typeof node.valid_from === "number" ? node.valid_from : null;
      const to = typeof node.valid_to === "number" ? node.valid_to : null;
      if (from === null && to === null) return;
      const playhead = geographicTemporal.selection.playheadEpochSeconds;
      if (from !== null && playhead < from) geographicTemporal.setPlayhead(from);
      else if (to !== null && playhead > to) geographicTemporal.setPlayhead(to);
    },
    [
      focusEntityInMap,
      geographicTemporal,
      getNodeById,
      investigation.allTime,
    ],
  );

  useGraphUndoShortcuts({
    active: isActive,
    canRedo: graphRedoHistory.length > 0,
    canUndo: graphUndoHistory.length > 0,
    onRedo: handleRedoGraphChange,
    onUndo: handleUndoGraphChange,
  });

  const { handleFullReset: resetCompactPane } = useCompactPaneReset({
    filters,
    clearSelection,
    setSelectedNodeId,
    setContextMenu,
    setLocatorSelectionKey,
    setHiddenNodes,
    setFocusTunnelMode,
    setGraphUndoHistory,
    setGraphRedoHistory,
    setSelectedGroupNodeIds,
    setLassoMode,
    setPathSource,
    canvasPositionByIdRef,
    setCanvasLayoutDirty,
    setCanvasGroupAction,
    nextCanvasActionId,
    clearPath,
    clearNodeHighlights,
    setPathOnlyView,
    setShapeMode,
    refitGraph,
    loadGraph,
  });
  const handleFullReset = useCallback(() => {
    setShowIsolatedNodes(true);
    resetGeoTemporalWindow();
    resetCompactPane();
  }, [resetCompactPane, resetGeoTemporalWindow]);

  const { options: colorPropertyOptions } = useColorProperties(projectId, filters.layer);
  const colorPropertyKeys = useMemo(
    () => colorPropertyOptions.map((option) => option.key),
    [colorPropertyOptions],
  );

  useCanvasCommandHandle({
    handleRef,
    loading,
    error,
    nodes,
    edges,
    graphNodeCount,
    graphEdgeCount,
    meta,
    filters,
    sizeMetric,
    colorMode,
    shapeMode,
    pathSource,
    pathOnly,
    canShowPathOnly,
    projectionRecomputing,
    selectedNodeId,
    highlightedPath,
    highlightedNodeIds,
    hiddenNodes,
    getGeoTemporalSelection: geographicTemporal.getPersistedSelection,
    restoreGeoTemporalSelection: geographicTemporal.restore,
    refreshLive: geographicTemporal.acceptLiveUpdate,
    persistedGeoState: investigation.persisted,
    restorePersistedGeoState: investigation.restore,
    searchResults,
    handleFullReset,
    loadGraph,
    selectNode,
    updateSizeMetric,
    updateColorMode,
    updateColorSelection,
    colorPropertyKeys,
    setShapeMode,
    setPathOnlyView,
    clearPath,
    clearNodeHighlights,
    highlightPath,
    includeSubgraph,
    highlightNodes,
    refitGraph,
    recomputeProjection,
    clearSelection,
    setSelectedNodeId,
    selectOrLoadNode,
    focusEntityOnMap: handleFocusEntity,
    findPath,
    searchEntities,
    setHiddenNodes,
  });

  // Which properties this project can be coloured by. Fetched per pane rather
  // than hoisted: a pane is the unit that owns a colour selection, and the
  // response is small, cached by the API client and shared across panes on the
  // same project.

  // Entity types in first-appearance order: the renderer assigns palette
  // index by that order, so the legend must derive from the same sequence.
  const legendEntityTypes = useMemo(() => {
    const seen: string[] = [];
    for (const node of nodes) {
      const type = node.entity_type;
      if (type && !seen.includes(type)) seen.push(type);
    }
    return seen;
  }, [nodes]);

  // The two colour legends -- the panel and the map key -- must read the
  // SAME inputs, so the shared ones are named once here.
  const colorLegendEntityTypes = binaryGraph?.entityTypes ?? legendEntityTypes;
  const legendTypeColors = useMemo(
    () =>
      binaryGraph
        ? typePresentation.colors
        : new Map([
            ...nodes.flatMap((node) => node.color ? [[node.entity_type, node.color] as const] : []),
            ...typePresentation.colors,
          ]),
    [binaryGraph, nodes, typePresentation.colors],
  );
  const colorLegendTypeCounts = meta?.type_counts ?? null;
  const colorLegendCommunityCount = meta?.communities_detected ?? null;

  const {
    controls: geographicTemporalControls,
    allTimeControl: geoAllTimeControl,
    hasRecordedTracks,
    onRecordedTimeDomain,
  } = useGeoTimelineControls(
    projectId,
    geographicTemporal,
    investigation.allTime,
    setGeoAllTime,
    relationalTemporal.validTimeDomain,
  );

  const problemsOnly = geographic && visibility.status === "problems";

  // Replaying a map means replaying where things were. A graph's clock runs on
  // its links' dates, which the relational view already works out for itself.
  const showTimeline =
    visibility.timeline === "recorded"
      ? !geographic || hasRecordedTracks
      : visibility.timeline;

  // The map key's "Colored by" section: the same model the colour panel
  // derives, computed here because the map overlay renders outside that
  // panel and must state the SAME encoding the canvas is drawing.
  // ``object_state`` is excluded: its rows come from the replay sidecar the
  // geographic canvas owns, and the map key already has a section for them.
  const geoColorLegend = useMemo<{
    label: string;
    model: ColorLegendModel;
  } | null>(() => {
    if (!geographic || colorSelection.kind === "object_state") return null;
    const option =
      colorSelection.kind === "property"
        ? (colorPropertyOptions.find(
            (candidate) => candidate.key === colorSelection.key,
          ) ?? null)
        : null;
    const label =
      colorSelection.kind === "property"
        ? (option?.label ?? colorSelection.key.replace(/_/g, " "))
        : colorSelection.kind === "community"
          ? defineSourceText("Cluster")
          : defineSourceText("Type");
    return {
      label,
      model: buildColorLegendModel({
        selection: colorSelection,
        graph: binaryGraph,
        entityTypes: colorLegendEntityTypes,
        entityTypeColors: legendTypeColors,
        typeCounts: colorLegendTypeCounts,
        communityCount: colorLegendCommunityCount,
        option,
        loading: loading || geoWindowPending,
      }),
    };
  }, [
    binaryGraph,
    colorLegendCommunityCount,
    colorLegendEntityTypes,
    legendTypeColors,
    colorLegendTypeCounts,
    colorPropertyOptions,
    colorSelection,
    geoWindowPending,
    geographic,
    loading,
  ]);

  if (!projectId) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
        {i18nT("Loading project…")}
      </div>
    );
  }

  const portaledHeaderTools =
    headerToolsSlot && isActive
      ? createPortal(
          <>
            <NetworkLayerSelect value={filters.layer} onChange={(layer) => {
              clearPath();
              clearNodeHighlights();
              clearSelection();
              handleFilterChange({ layer, entity_types: [], relationship_types: [], center_entity_ids: [], property_filters: {} });
            }} />
            {geographic ? (
              <div
                ref={setGeoHeaderSlot}
                className="flex shrink-0 items-center gap-1"
              />
            ) : null}
            {!geographic ? (
              <CompactOntologyHeaderTools
                selectedGroupNodeIds={selectedGroupNodeIds}
                refitGraph={refitGraph}
                lassoMode={lassoMode}
                handleToggleLassoMode={handleToggleLassoMode}
                graphUndoHistoryLength={graphUndoHistory.length}
                handleUndoGraphChange={handleUndoGraphChange}
                graphRedoHistoryLength={graphRedoHistory.length}
                handleRedoGraphChange={handleRedoGraphChange}
                hasActionTarget={hasActionTarget}
                handleExpandGroup={handleExpandGroup}
                focusTunnelMode={focusTunnelMode}
                handleToggleFocusTunnel={handleToggleFocusTunnel}
                runCanvasGroupAction={runCanvasGroupAction}
                handleHideGroup={handleHideGroup}
                handleIsolateGroup={handleIsolateGroup}
                canShowPathOnly={canShowPathOnly}
                pathOnly={pathOnly}
                handleTogglePathOnly={handleTogglePathOnly}
                handleClearPath={handleClearPath}
                handleFullReset={handleFullReset}
              />
            ) : null}
          </>,
          headerToolsSlot,
        )
      : null;

  return (
    <NodeCardPrefetch projectId={projectId} options={summaryCardOptions} typeCards={entityTypeCards.byType}>
    <div
      ref={setPaneRootElement}
      className={`relative h-full bg-background ${geographic && visibility.status && !problemsOnly ? "grid grid-cols-[minmax(0,1fr)] grid-rows-[minmax(0,1fr)_auto]" : ""}`}
      onPointerDownCapture={(event) => {
        lastPointerDownRef.current = {
          x: event.clientX,
          y: event.clientY,
          at: performance.now(),
        };
      }}
    >
      <CompactOntologyControlPortals
        active={isActive}
        geographic={geographic}
        slots={{
          filter: filterSlot,
          legend: legendSlot,
          region: regionSlot,
        }}
        filter={{
          mode: "entities",
          meta: filterMeta ?? meta,
          filters,
          typeColorMap: { ...typeColorMap, ...Object.fromEntries(typePresentation.colors) },
          collapsed: false,
          projectId,
          onFilterChange: handleFilterChange,
        }}
        legend={{
          selection: colorSelection,
          onSelectionChange: updateColorSelection,
          propertyOptions: colorPropertyOptions,
          graph: binaryGraph,
          entityTypes: colorLegendEntityTypes,
          entityTypeColors: legendTypeColors,
          typeCounts: colorLegendTypeCounts,
          communityCount: colorLegendCommunityCount,
          loading,
          showIsolatedNodes,
          isolatedNodeCount,
          onShowIsolatedNodesChange: setShowIsolatedNodes,
          showLabels: geographic ? investigation.showLabels : showLabels,
          onShowLabelsChange: geographic
            ? investigation.setShowLabels
            : setShowLabels,
          sizeMetric,
          onSizeMetricChange: updateSizeMetric,
          showColor: visibility.styling,
          showNodeSize: visibility.nodeSize,
          onOpenMapStyle: geographic ? () => setMapStyleOpen(true) : undefined,
        }}
        onGeoChromeSlot={setGeoChromeSlot}
        geoHeaderSlot={geoHeaderSlot}
        region={{
          result:
            regionSelect.selection ||
            regionSelect.pendingZoneId ||
            regionSelect.error ||
            investigation.spaceTimeSearch
              ? {
                  selection: regionSelect.selection,
                  pending: regionSelect.pendingZoneId !== null,
                  error: regionSelect.error,
                  onClear: () => {
                    regionSelect.clear();
                    investigation.setSpaceTimeSearch(null);
                  },
                  onSelectEntities: setSelectedGroupNodeIds,
                  onSelectSpaceTimeResult: handleSelectSpaceTimeResult,
                  initialSpaceTimeRunId:
                    investigation.spaceTimeSearch?.run_id ?? null,
                  savedZoneName:
                    drawnZones.find(
                      (zone) =>
                        zone.id === investigation.spaceTimeSearch?.zone_id,
                    )?.name ?? null,
                  onSpaceTimeRunChange: (runId: string) => {
                    if (!regionSelect.selection) return;
                    investigation.setSpaceTimeSearch({
                      run_id: runId,
                      zone_id: regionSelect.selection.zoneId,
                    });
                  },
                  onIsolateEntities: handleRegionIsolate,
                  timeWindow: {
                    startEpochSeconds:
                      geographicTemporal.selection.startEpochSeconds,
                    endEpochSeconds:
                      geographicTemporal.selection.endEpochSeconds,
                  },
                }
              : null,
          drawing: {
            mode: drawing.mode,
            onModeChange: drawing.setMode,
            zones: drawnZones,
            editingZoneId: drawing.editingZoneId,
            onEditZone: drawing.setEditingZoneId,
            onRenameZone: drawing.renameZone,
            onToggleZone: handleToggleZoneFilter,
            onSetZoneTone: drawing.setZoneTone,
            onDeleteZone: drawing.deleteZone,
            onSelectRegion: regionSelect.run,
            pendingZoneId: regionSelect.pendingZoneId,
            draftVertexCount: drawing.draft.length,
            draftInvalid: drawing.draftInvalid,
            canDraw: drawing.canDraw,
            error: drawing.error ? i18nT(drawing.error) : null,
            onDismissError: drawing.clearError,
          },
        }}
        annotation={{
          mode: annotations.mode,
          onModeChange: annotations.setMode,
          annotations: investigation.annotations,
          draftLength: annotations.draft.length,
          onFinishLine: annotations.finishLine,
          onCancel: annotations.cancel,
          onSelect: annotations.select,
          onClearSelection: annotations.clearSelection,
          selectedId: annotations.selectedId,
          onUpdate: annotations.update,
          onAddComment: annotations.addComment,
          onRemove: annotations.remove,
        }}
        history={{
          canUndo: investigation.canUndoMarkup,
          canRedo: investigation.canRedoMarkup,
          onUndo: undoMarkup,
          onRedo: redoMarkup,
        }}
        relationships={{
          visible: investigation.showRelationships,
          onToggle: () =>
            investigation.setShowRelationships(
              !investigation.showRelationships,
            ),
        }}
        trails={{
          visible: investigation.showTrails,
          onToggle: () => investigation.setShowTrails(!investigation.showTrails),
        }}
      />
      {portaledHeaderTools}
      {visibility.status ? (
        <CompactOntologyStatusOverlays
          geographic={geographic}
          problemsOnly={problemsOnly}
          pickMode={pickMode}
          error={error}
          graphNodeCount={graphNodeCount}
          graphEdgeCount={graphEdgeCount}
          meta={meta}
          graphWindow={graphWindow}
          windowStatusTitle={windowStatusTitle}
          renderStats={renderStats}
          projectionLabel={projectionLabel}
          projectionTone={projectionTone}
          projection={projection}
          projectionBusy={projectionBusy}
          recomputeProjection={recomputeProjection}
        />
      ) : null}
      {visibility.status && locatorSelectionKey ? (
        <LocatorSelectionBanner onDismiss={dismissLocatorSelection} />
      ) : null}
      {showTimeline && !loading && (geographic || graphNodeCount > 0) ? (
        <NetworkGraphBottomControls
          geographicView={geographic}
          relational={relationalTemporal}
          geographic={geographicTemporalControls}
          geographicAllTime={geoAllTimeControl}
          incidents={geoIncidents}
          onSelectIncident={handleSelectIncident}
          contextEvents={geoContextTimeline.events}
          contextEventsLoading={geoContextTimeline.loading}
          contextEventsFailed={geoContextTimeline.failed}
          contextEventsIncomplete={geoContextTimeline.incomplete}
          onSelectContextEvent={geoContextTimeline.select}
          liveStatus={operationalMapLiveStatus}
          timelineCollapsed={investigation.timelineCollapsed}
          onTimelineCollapsedChange={investigation.setTimelineCollapsed}
        />
      ) : null}
      {/* Keep an existing graph interactive while background projection
       *  preparation runs; only show the full spinner before any graph
       *  has rendered. */}
      <NetworkAnalysisProgress projectId={projectId} />
      {!geographic &&
        (loading || (projectionPreparing && graphNodeCount === 0)) && (
          <CenteredSpinner />
        )}
      {/* The geographic canvas states its own loading, preparing and empty
       *  states — no binding, nothing placed, nothing in view and "still being
       *  built" are different answers and it gives the right one, so the
       *  relational spinner and "no data" copy would only be wrong. */}
      {!geographic &&
        !loading &&
        !projectionPreparing &&
        graphNodeCount === 0 && (
          <RelationalEmptyState
            meta={meta}
            filters={filters}
            error={error}
            onReload={handleFilterChange}
          />
        )}
      {geographic && (
        <GeographicNetworkCanvas
          projectId={projectId}
          embedded={embedded}
          typePresentation={typePresentation}
          graph={binaryGraph}
          loading={loading}
          preparing={projectionPreparing}
          artifactRequest={meta?.graph_projection?.artifact_request ?? null}
          onRetryBuild={
            meta?.graph_projection?.can_recompute
              ? retryGeoArtifactBuild
              : undefined
          }
          selectedNodeId={selectedNodeId}
          selectedEntity={selectedNode}
          highlightedNodeIds={geoHighlightedNodeIds}
          hiddenIds={hiddenIds}
          actionableEntityIds={geoActionTargets.entityIds}
          actionTargetEntityIds={geoActionTargets.targetEntityIds}
          actionPreview={geographicTemporal.simulation}
          minMentionCount={filters.min_mention_count}
          entityTypes={filters.entity_types}
          focusEntityIds={filters.center_entity_ids}
          onClearFocus={() => handleFilterChange({ center_entity_ids: [] })}
          relationshipTypes={filters.relationship_types}
          sizeMetric={sizeMetric}
          colorSelection={colorSelection}
          colorLegend={geoColorLegend}
          temporalAllTime={investigation.allTime}
          onRecordedTimeDomain={onRecordedTimeDomain}
          drawing={drawing}
          annotationLayers={annotations.layers}
          annotationMode={annotations.mode}
          onAnnotationClick={annotations.onClick}
          annotationDragHandlers={annotations.dragHandlers}
          annotationDragging={annotations.dragging}
          imageryFrames={imageryFrames}
          showImagery={investigation.showImagery}
          onShowImageryChange={investigation.setShowImagery}
          fitToken={fitToken}
          focusLocation={geoFocusLocation}
          chromeSlot={geoChromeSlot}
          headerToolsSlot={geoHeaderSlot}
          showLabels={investigation.showLabels}
          showRelationships={investigation.showRelationships}
          showTrails={investigation.showTrails}
          basemapStyle={investigation.basemapStyle}
          overlays={investigation.overlays}
          onOverlaysChange={investigation.setOverlays}
          placeLabels={investigation.placeLabels}
          placeLabelSize={investigation.placeLabelSize}
          onBasemapStyleChange={investigation.setBasemapStyle}
          onPlaceLabelsChange={investigation.setPlaceLabels}
          onPlaceLabelSizeChange={investigation.setPlaceLabelSize}
          mapStyleDialogOpen={mapStyleOpen}
          onMapStyleDialogOpenChange={setMapStyleOpen}
          mapMode={investigation.mapMode}
          clusteredTypeOverrides={investigation.renderModes}
          regionLevel={investigation.regionLevel}
          onRegionLevelChange={investigation.setRegionLevel}
          regionEntityType={investigation.regionEntityType}
          regionCounts={investigation.regionCounts}
          onRegionCountsChange={investigation.setRegionCounts}
          onSelectRegionEntities={handleRegionEntities}
          onMapModeChange={investigation.setMapMode}
          onSelectNode={handleGeoSelectNode}
          onMapContextMenu={handleGeoMapContextMenu}
          alertResult={geoIncidents}
          temporal={geographicTemporal.selection}
          playing={geographicTemporal.playing}
          live={geographicTemporal.live}
          liveRevision={geographicTemporal.liveRevision}
          windowPending={geoWindowPending}
          onViewportChange={handleGeoViewportChange}
          initialCamera={investigation.cameraRestore}
          onCameraChange={investigation.setCamera}
          showActionPlans={canUseGeoActions}
        />
      )}
      {!geographic && !loading && graphNodeCount > 0 && (
        <NetworkCanvas
          showLabels={showLabels}
          nodes={nodes}
          edges={edges}
          binaryGraph={binaryGraph}
          asOfEpochSeconds={relationalTemporal.asOfEpochSeconds}
          minMentionCount={filters.min_mention_count}
          hiddenIds={hiddenIds}
          highlightedPath={highlightedPath}
          highlightedNodeIds={highlightedNodeIds}
          selectedGroupNodeIds={selectedGroupNodeIds}
          lassoMode={lassoMode}
          groupAction={canvasGroupAction}
          selectedNodeId={selectedNodeId}
          selectedNodeLabel={
            selectedNode?.profile?.display_name ??
            selectedNode?.canonical_name ??
            null
          }
          onNodeClick={handleNodeClick}
          onNodeRightClick={handleNodeRightClick}
          onBackgroundClick={handleBackgroundClick}
          onGroupSelectionChange={handleGroupSelectionChange}
          shapeMode={shapeMode}
          sizeMetric={sizeMetric}
          colorSelection={colorSelection}
          entityTypeColors={typePresentation.colors}
          renderer={renderer}
          fitToken={fitToken}
          onViewportChange={handleViewportChange}
          onLayoutDirtyChange={setCanvasLayoutDirty}
          onNodePositionsCommit={handleNodePositionsCommit}
          onRenderStatsChange={handleRenderStatsChange}
        />
      )}
      <CompactPaneSearch
        visible={visibility.search}
        headerSlot={headerSearchSlot}
        results={searchResults}
        onSearch={searchEntities}
        onPick={handleSearchPickWithMapFocus}
        pathSource={pathSource}
        onPickPathTarget={handlePathTarget}
        onCancelPath={handleCancelPath}
      />
      {/* Node summary card — the default result of a node click, portalled
       *  to the body at the click point. Deliberately NOT gated on
       *  ``visibility.inspector``: in app-workspace embeds the side panel
       *  does not exist and this card is the only inspection surface. Only
       *  the "Open details" handoff needs a real panel to land in. */}
      {nodeSummary && isActive && summaryCardEnabled(summaryCardOptions)
        ? createPortal(
            <NodeSummaryPopover
              // One key per opening: a dragged position belongs to this
              // click, so a new node or click point starts fresh.
              key={`${nodeSummary.nodeId}:${nodeSummary.x}:${nodeSummary.y}`}
              nodeId={nodeSummary.nodeId}
              x={nodeSummary.x}
              y={nodeSummary.y}
              projectId={projectId}
              node={getNodeById(nodeSummary.nodeId)}
              canOpenDetails={hasDetailPanel}
              cardOptions={summaryCardOptions}
              typeCards={entityTypeCards.byType}
              canEditCard={canEditCard}
              onSaveTypeCard={handleSaveTypeCard}
              onCardLink={onCardLink}
              onOpenDetails={(id) => selectOrLoadNode(id, "never")}
              onOpenEntityPage={onOpenEntityPage}
              onClose={() => setNodeSummary(null)}
              boundaryElement={paneRootElement}
              contextRows={nodeSummary.contextRows}
            />,
            document.body,
          )
        : null}
      {visibility.inspector || visibility.contextActions ? (
        <CompactOntologyDetailPortals
          key={canUseGeoActions ? "live" : "historical"}
          detailSlot={detailSlot}
          isActive={isActive}
          projectId={projectId}
          selectedNode={selectedNode}
          selectedNodeLoading={selectedNodeLoading}
          asOfEpochSeconds={
            geographic
              ? geographicTemporal.selection.playheadEpochSeconds
              : relationalTemporal.asOfEpochSeconds
          }
          setLocatorSelectionKey={setLocatorSelectionKey}
          setSelectedNodeId={setSelectedNodeId}
          clearSelection={clearSelection}
          handleExploreAround={handleExploreAround}
          selectOrLoadNode={selectOrLoadNode}
          handleFindPath={handleFindPath}
          handleShow3dData={siteModelPreview.open}
          contextMenu={visibility.contextActions ? contextMenu : null}
          setContextMenu={setContextMenu}
          selectNode={selectNode}
          loadGraph={loadGraph}
          setHiddenNodes={setHiddenNodes}
          handleExpandByRelType={handleExpandByRelType}
          canUseActions={canUseGeoActions}
          actionTargetEntityIds={geoActionTargets.targetEntityIds}
          onPreviewAction={geographicTemporal.enterSimulation}
          actionPreview={geographicTemporal.simulation}
        />
      ) : null}
      {visibility.contextActions ? (
        <GeoMapContextMenuPortal
          state={geoMapContextMenu}
          entityLabel={(entityId) => getNodeById(entityId)?.label ?? entityId}
          setPlayhead={geographicTemporal.setPlayhead}
          setFocus={setGeoFocusLocation}
          selectEntity={handleGeoSelectNode}
          setDrawingMode={drawing.setMode}
          editRegion={drawing.setEditingZoneId}
          clearAnnotationSelection={annotations.clearSelection}
          inspectRegion={regionSelect.run}
          toggleRegionFilter={handleToggleZoneFilter}
          selectAnnotation={annotations.select}
          onClose={() => setGeoMapContextMenu(null)}
        />
      ) : null}
      {visibility.inspector ? (
        <GeoSiteModelDialog
          preview={siteModelPreview.preview}
          onClose={siteModelPreview.close}
        />
      ) : null}
    </div>
    </NodeCardPrefetch>
  );
}
