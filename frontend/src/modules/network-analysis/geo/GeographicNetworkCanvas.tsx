import { useGeoCardHover } from "./useGeoCardHover";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { createPortal } from "react-dom";
import type { Layer, MapViewState } from "@deck.gl/core";
import type { Map as MapLibreMap } from "maplibre-gl";
import type { MapboxOverlay } from "@deck.gl/mapbox";
// The map's own chrome -- the attribution control most importantly -- is
// unstyled without this. An unreadable licence line is not a displayed licence
// line, so the stylesheet is imported by the component that mounts the map
// rather than left to a global the pane cannot see.
import "maplibre-gl/dist/maplibre-gl.css";

import { useTheme } from "@/providers/ThemeProvider";
import { useI18n } from "@/lib/i18n";
import { isWebglAvailable } from "@lodge-labs/gpu-graph";
import { NetworkWebglUnavailable } from "../NetworkWebglUnavailable";
import { viewModeCapabilities } from "../networkViewMode";
import { COLOR_SELECTION_ENTITY_TYPE, DEFAULT_SIZE_METRIC } from "../types";
import {
  EVIDENCE_CLASS_SOURCE_BACKED,
  type PackedNetworkBinaryGraph,
} from "../network-binary-format";
import { basemapUnavailableMessage, GEO_MAX_ZOOM } from "./geoBasemap";
import { geoNodeBounds, snapGeoBounds, viewportBounds } from "./geoCoordinates";
import {
  buildGeoEvidenceArcs,
  createGeoEvidenceLayers,
  geoEvidenceLegend,
  MODEL_INFERRED_LABEL,
  SOURCE_BACKED_LABEL,
  UNCLASSIFIED_LABEL,
  type GeoArcHover,
} from "./geoEvidence";
import {
  declutterGeoLabels,
  quantizeGeoLabelCamera,
} from "./geoLabelDeclutter";
import {
  buildGeoLabels,
  createGeoLabelLayer,
  createGeoNodeLayer,
  GEO_LABEL_LAYER_ID,
  GEO_NODE_LAYER_ID,
  type GeoLabelDatum,
  LABEL_NODE_GAP_PX,
} from "./geoNodeLayers";
import { geoDotRadiusScale } from "./geoMarkMode";
import {
  SPIDERFY_MAX_LEGS,
  SPIDERFY_MIN_ZOOM,
  createSpiderfyLayers,
  groundedSpiderfyGroups,
  markMembers,
  placedMembers,
  placedPositionKeys,
  sceneMembers,
  spiderfyStacks,
  groupsInBounds,
  spiderfiedMemberEntityIds,
  spiderfiedMemberIndices,
  type GroundedSpiderfyGroup,
  type SpiderfyGroup,
  type SpiderfyMember,
} from "./geoSpiderfy";
import {
  buildGeoEmphasis,
  buildGeoFocusNodeData,
  buildGeoScene,
  isNodePlaced,
  samePositionOverrides,
  geoNodeDataForElevation,
  geoNodeDataSuppressingEntityIds,
  placedNodeIndices,
  sameIdSet,
} from "./geoScene";
import {
  colorLegendWithDatedPlaces,
  geoAssetMarkFill,
  geoAssetMarkLegend,
  geoDatedPlaceKeyCounts,
} from "./geoAssetMarkKey";
import type { GeoTrackPosition } from "./geoTracks";
import { geoPlacementSummary } from "./geoPlacementSummary";
import { CenteredSpinner } from "../CenteredSpinner";
import {
  GeoEdgeHoverReadout,
  GeoHoverReadout,
  GeoEmptyNotices,
  GeoTemporalReadErrorNotice,
  GeoTerrainNotice,
} from "./GeoCanvasNotices";
import { geoPendingOverlay } from "./geoPendingOverlay";
import {
  buildGeoClusterIndex,
  geoClusterRows,
  clusterBubblesWanted,
  createGeoClusterLayers,
  geoClusterExpansion,
  geoClusterFrame,
  groundedClusters,
  partitionStuckClusters,
  type GeoClusterFrame,
  type GeoStuckCluster,
} from "./geoClusters";
import { syncGeoHeatmap } from "./geoHeatmapLayer";
import { GEO_MAP_MODES } from "./geoMapMode";
import { GeoMapModeControl } from "./GeoMapModeControl";
import { useGeoBasemap } from "./useGeoBasemap";
import { EMPTY_TYPE_PRESENTATION, type GeoTypeRenderMode } from "./useGeoEntityIcons";
import { useGeoIconMarks } from "./useGeoIconMarks";
import { useGeoTracks } from "./useGeoTracks";
import { useGeoTrackAnimation } from "./useGeoTrackAnimation";
import { useGeoShapeHold, useGeoShapeTypes, useGeoZones } from "./useGeoZones";
import { useGeoExtrudedZones } from "./useGeoExtrudedZones";
import {
  geoZoneAt,
  markGeoZone,
  syncGeoZoneAnswer,
  type ZoneEntityColor,
} from "./geoZoneLayer";
import { syncGeoOverlays } from "./geoOverlays";
import { geoOverlayProjectPrefix } from "./geoMapOrigin";
import { useGeoOverlays } from "./useGeoOverlays";
import { useGeoMapLibre } from "./useGeoMapLibre";
import { useGeoFocusLocation } from "./useGeoFocusLocation";
import {
  terrainGround,
  useGeoTerrainElevations,
} from "./useGeoTerrainElevations";
import type { GeoMarkPosition } from "./geoGround";
import { DEFAULT_TILES3D_SET, tiles3dUnavailableMessage } from "./geoTiles3d";
import { useGeoTiles3d } from "./useGeoTiles3d";
import { GeoSiteModelControl } from "./GeoSiteModelControl";
import { useGeoSiteModels } from "./useGeoSiteModels";
import { GeoEvidenceLegend } from "./GeoEvidenceLegend";
import { GeoTrackLegend } from "./GeoTrackLegend";
import { GeoOffMapAlertsPanel, GeoPlacementPanel } from "./GeoPlacementPanel";
import { GeoPlacementDiagnostics } from "./GeoPlacementDiagnostics";
import { geoHistoryMarkRows } from "./geoHistory";
import type { GeoAssetMarker } from "./geoAssetMarks";
import { useGeoAlertLayers } from "./useGeoAlertLayers";
import { useGeoActionRings } from "./useGeoActionRings";
import type { GeoAlertOnMap } from "./useGeoAlerts";
import { GeoCameraControl } from "./GeoCameraControl";
import { GeoStateLegend } from "./GeoStateLegend";
import {
  GeoMapLegend,
  type GeoAggregateKey,
  type StateLegendEntry,
} from "./GeoMapLegend";
import { useGeoRegions } from "./useGeoRegions";
import { formatNumber } from "@/lib/format";
import { geoRegionAt, regionValueText } from "./geoRegions";
import { DEFAULT_PLACE_LABEL_STYLE } from "./geoMapStyle";
import { GeoMapStyleDialog } from "./GeoMapStyleDialog";
import { outsideValidWindow } from "../graph-types";
import { snapToValidTimeBoundary, validTimeBoundaries } from "./geoTemporal";
import { buildObjectStateColors } from "./geoObjectStateColors";
import { useGeoReplaySidecars } from "./useGeoReplaySidecars";
import { useGeoTimeSeriesAtPlayhead } from "./useGeoTimeSeriesAtPlayhead";
import { clampPitch, normalizeBearing, geoArtifactFitKey } from "./geoCamera";
import {
  sampleTerrainElevation,
  geoElevationModelMatrix,
  geoFlatPlaneMatrix,
} from "./geoElevation";
import { useGeoCameraFit } from "./useGeoCameraFit";
import { usePersistedGeoCamera } from "./usePersistedGeoCamera";
import type { GeoPointerInfo } from "./drawing/types";
import { buildGeoLayerStack } from "./geoLayerStack";
import type { GeographicNetworkCanvasProps as GeographicNetworkCanvasPropsType } from "./geographicNetworkCanvasProps";
import { GeoImageryControl } from "./geoImagery";
import {
  geoRouteStatePresentation,
  useGeoCourseOfActions,
} from "./useGeoCourseOfActions";
import { useGeoSelectedRoutePlan } from "./useGeoSelectedRoutePlan";
import { geoContextTarget } from "./geoContextTarget";
import {
  createGeoImageryLayer,
  selectGeoImageryFrame,
} from "./geoImageryLayer";

export type { GeographicNetworkCanvasProps } from "./geographicNetworkCanvasProps";

/** The camera the pane opens on before an artifact arrives: the whole planet,
 *  because guessing a region would be a claim about where the data is. */
const DEFAULT_VIEW_STATE: MapViewState = {
  longitude: 0,
  latitude: 20,
  zoom: 1,
  pitch: 0,
  bearing: 0,
};

/** Stable identity for "no type filter", so the scene memos do not rebuild on
 *  every render of a pane that filters nothing. */
const EMPTY_TYPE_FILTER: readonly string[] = [];
const EMPTY_TYPE_SET: ReadonlySet<string> = new Set<string>();
const NO_RENDER_OVERRIDES: ReadonlyMap<string, GeoTypeRenderMode> = new Map();
const EMPTY_ENTITY_ID_SET: ReadonlySet<string> = new Set();
const EMPTY_POSITIONS: ReadonlyMap<string, GeoTrackPosition> = new Map();
const EMPTY_KEY_MAP: ReadonlyMap<string, string> = new Map();
const EMPTY_STUCK_CLUSTERS: GeoStuckCluster[] = [];
const EMPTY_ID_SET: ReadonlySet<string> = new Set();
const EMPTY_INDEX_SET: ReadonlySet<number> = new Set();

/** How far the rest of the scene recedes while a selection is focused. Low
 *  enough that an unrelated link stops competing for attention, high enough
 *  that the map still reads as a network rather than as a handful of dots. */
const FOCUS_DIM_OPACITY = 0.16;

/** Width multiplier for a focused link. The evidence classes keep their own
 *  colours and shapes inside the focused set: an analyst reading one
 *  facility's dependencies still has to see which of them are guesses. */
const FOCUS_ARC_WIDTH_SCALE = 1.6;

/** The coordinate space this pane is for. Stated once, from the record that
 *  says what a geographic view implies. */
const GEOGRAPHIC_SPACE = viewModeCapabilities("geographic").space;

/**
 * The geographic pane's canvas.
 *
 * Geography is a second coordinate space on the same projection, not a second
 * graph: the nodes, edges, palette and metrics are the ones the relational
 * pane draws, read out of the same packed artifact. What changes is the view
 * (``MapView`` instead of ``OrthographicView``), the coordinate system
 * (``LNGLAT``), and the fact that a node's position is now a claim about the
 * world that the pane must be able to defend. Hence the placement panel, which
 * is mounted unconditionally.
 */
const NO_OVERLAYS: string[] = [];

export function GeographicNetworkCanvas({
  projectId,
  typePresentation = EMPTY_TYPE_PRESENTATION,
  graph,
  loading = false,
  preparing = false,
  artifactRequest = null,
  onRetryBuild,
  windowPending = false,
  selectedNodeId = null,
  selectedEntity = null,
  highlightedNodeIds = [],
  hiddenIds,
  actionableEntityIds = EMPTY_ENTITY_ID_SET,
  actionTargetEntityIds,
  actionPreview = null,
  spotlightKeys,
  minMentionCount = 1,
  entityTypes = EMPTY_TYPE_FILTER,
  clusteredTypeOverrides = NO_RENDER_OVERRIDES,
  focusEntityIds = EMPTY_TYPE_FILTER,
  onClearFocus,
  relationshipTypes = EMPTY_TYPE_FILTER,
  sizeMetric = DEFAULT_SIZE_METRIC,
  colorSelection = COLOR_SELECTION_ENTITY_TYPE,
  colorLegend = null,
  temporalAllTime = false,
  onRecordedTimeDomain,
  drawing,
  annotationLayers = [],
  annotationMode = "pan",
  onAnnotationClick,
  annotationDragHandlers,
  annotationDragging = false,
  imageryFrames = [],
  showImagery = false,
  onShowImageryChange,
  fitToken = 0,
  focusLocation = null,
  chromeSlot = null,
  headerToolsSlot = null,
  showLabels,
  showRelationships,
  showTrails = false,
  basemapStyle = null,
  overlays = NO_OVERLAYS,
  onOverlaysChange,
  placeLabels = DEFAULT_PLACE_LABEL_STYLE.labels,
  placeLabelSize = DEFAULT_PLACE_LABEL_STYLE.size,
  onBasemapStyleChange,
  onPlaceLabelsChange,
  onPlaceLabelSizeChange,
  mapStyleDialogOpen = false,
  onMapStyleDialogOpenChange,
  mapMode,
  regionLevel = "auto",
  regionEntityType = null,
  onRegionLevelChange,
  regionCounts = true,
  onRegionCountsChange,
  onSelectRegionEntities,
  onMapModeChange,
  onSelectNode: onSelectNodeProp,
  onMapContextMenu,
  embedded = false,
  onViewportChange,
  temporal,
  playing,
  live,
  alertResult,
  liveRevision,
  initialCamera,
  onCameraChange,
  showActionPlans = false,
}: GeographicNetworkCanvasPropsType) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const [diagnosticsOpen, setDiagnosticsOpen] = useState(false);
  const [bindingRevision, setBindingRevision] = useState(0);
  // MapLibre owns the map canvas and camera; deck.gl draws analytical layers
  // in a transparent foreground canvas. See ``useGeoMapLibre``.
  const mapRef = useRef<MapLibreMap | null>(null);
  const overlayRef = useRef<MapboxOverlay | null>(null);
  // Deck invokes a picked layer's own click callback before the overlay's
  // catch-all callback. Sharing this gesture flag with both levels is what
  // prevents a right-click from selecting the entity (and opening its
  // inspector) before the context menu can take ownership of the gesture.
  const secondaryGestureState = useMemo(() => ({ active: false }), []);
  const onSelectNode = useCallback(
    (entityId: string | null, contextRows?: string[]) => {
      if (secondaryGestureState.active) return;
      onSelectNodeProp?.(entityId, contextRows);
    },
    [onSelectNodeProp, secondaryGestureState],
  );
  // A place mark carries its own dates; the card says when the entity was
  // there before it says anything else about them.
  const onSelectTrackMark = useCallback(
    (entityId: string, marker: GeoAssetMarker) =>
      onSelectNode(entityId, geoHistoryMarkRows(marker)),
    [onSelectNode],
  );
  // Bumped when the map instance is created. Style-layer effects key on this
  // because ``mapRef`` is a ref: an effect guarding on it runs once against
  // null and never again unless its own dependencies happen to change.
  const [mapReadyToken, setMapReadyToken] = useState(0);
  const [webglAvailable, setWebglAvailable] = useState(() =>
    isWebglAvailable(),
  );
  // React development mode intentionally mounts, tears down, and mounts the
  // tree again to expose unsafe effects. Constructing MapLibre during the
  // throwaway mount starts a full style/tile load and destroys its shared GL
  // context a moment later; the surviving mount then starts the same work
  // again. Apart from the visible double load, outstanding terrain renders can
  // reach the destroyed context and fail inside MapLibre's shader pipeline.
  // Waiting one animation frame means the probe mount is cancelled before it
  // allocates anything, while a real mount pays only one imperceptible frame.
  const [mapMountStable, setMapMountStable] = useState(false);
  useEffect(() => {
    const frame = window.requestAnimationFrame(() => setMapMountStable(true));
    return () => window.cancelAnimationFrame(frame);
  }, []);
  const [size, setSize] = useState({ width: 0, height: 0 });
  const [viewState, setViewState] = usePersistedGeoCamera(
    DEFAULT_VIEW_STATE,
    initialCamera,
    onCameraChange,
  );
  // The terrain height under the camera centre, which deck offsets its whole
  // scene by. Zero on a map with no terrain, which is also the identity for
  // the correction below.
  const [scenePlaneMetres, setScenePlaneMetres] = useState(0);
  // Which zone each highlight is on, so a mark can move without a re-render
  // and be put back after a style swap drops it.
  const markedZonesRef = useRef<{ hover: string | null; selected: string | null }>({
    hover: null,
    selected: null,
  });
  // Terrain arrives after the map instance. Tracks are first constructed with
  // a zero fallback, then sampled exactly once more when the DEM supplies the
  // camera-centre elevation. Do not key this to every elevation change: that
  // was the source of the previous zoom/pan lag.
  const terrainReadyRevision = scenePlaneMetres === 0 ? 0 : 1;
  const trackElevationFallbackRef = useRef(0);
  useEffect(() => {
    trackElevationFallbackRef.current = scenePlaneMetres;
  }, [scenePlaneMetres]);
  // The map is the app's theme, not a setting of its own. A dark application
  // around a light map is the incoherence an operator reads as a bug, so one
  // switch decides the tile source, the compositing, the label ink and the arc
  // colours together.
  const { resolved: theme } = useTheme();
  const { t: i18nT } = useI18n();

  useGeoFocusLocation(mapRef, focusLocation, mapReadyToken);
  // Regions mode used to draw no marks at all. When it is colouring a
  // specific entity type -- a country choropleth -- that type becomes the
  // fills and every OTHER layer can still draw on top; that is what makes a
  // composite picture expressible. Plain count-by-region (no entity type)
  // keeps aggregating everything, as before.
  const regionsComposeMarks = mapMode === "regions" && regionEntityType != null;
  const drawsEntities =
    GEO_MAP_MODES[mapMode].drawsIndividualEntities || regionsComposeMarks;
  // The hovered arc is stored WITH the artifact it was picked on. A new
  // artifact renumbers the edges, so a hover held across a reload would name a
  // different relationship than the one under the pointer; it is discarded at
  // read time rather than cleared in an effect.
  const [arcHover, setArcHover] = useState<{
    hover: GeoArcHover;
    graph: PackedNetworkBinaryGraph;
  } | null>(null);
  const fittedSignatureRef = useRef<string | null>(null);

  // The space this pane draws, from the view-mode record rather than a literal
  // repeated at every site that has to know what "geographic" implies.
  const geographic = graph?.coordinateSpace === GEOGRAPHIC_SPACE ? graph : null;
  const wrongSpace =
    graph !== null && graph.coordinateSpace !== GEOGRAPHIC_SPACE;

  // --- container size ------------------------------------------------------
  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;
    const observer = new ResizeObserver((entries) => {
      const rect = entries[0]?.contentRect;
      if (!rect) return;
      setSize({
        width: Math.round(rect.width),
        height: Math.round(rect.height),
      });
    });
    observer.observe(container);
    setSize({ width: container.clientWidth, height: container.clientHeight });
    return () => observer.disconnect();
  }, []);

  // The box the camera is looking at. Derived once: the window request, the
  // cluster query and the graticule all ask the same question, and three
  // separate derivations is three chances for the map to request one box and
  // aggregate another.
  const bounds = useMemo(
    () => viewportBounds(viewState, size),
    [viewState, size],
  );

  // --- scene ---------------------------------------------------------------
  // The pane's entity-type filter becomes a hidden set, which is the one
  // channel the scene builder already honours end to end: a hidden node gets
  // no radius, no colour and no edges, so a filtered map cannot leave a
  // dangling link to something it is not drawing.
  const { icons: iconByType, colors: entityTypeColors, clusteredTypes: declaredClusteredTypes } =
    typePresentation;

  // WHICH TYPES BECOME BUBBLES, resolved once for the whole pane.
  //
  // The ontology declares the default per type; ``clusteredTypeOverrides`` is
  // the operator changing their mind about one layer for as long as they are
  // looking at it, and is deliberately not persisted -- the declaration stays
  // the single durable answer, the way ``draw_order`` does.
  //
  // Empty while an explicit pane-wide mode is selected: "Clusters" means the
  // operator asked for every layer to aggregate, and "Heat" and "Regions"
  // replace per-entity marks entirely. Per-type rendering is what the default
  // points mode now means.
  const clusteredTypes = useMemo(() => {
    if (mapMode !== "points" && !regionsComposeMarks) return EMPTY_TYPE_SET;
    const resolved = new Set(declaredClusteredTypes);
    for (const [type, mode] of clusteredTypeOverrides) {
      if (mode === "cluster") resolved.add(type);
      else resolved.delete(type);
    }
    return resolved;
  }, [clusteredTypeOverrides, declaredClusteredTypes, mapMode, regionsComposeMarks]);

  /** Scene indices whose type renders as density rather than as dots. */
  const clusteredNodeIndices = useMemo(() => {
    const indices = new Set<number>();
    if (!geographic || clusteredTypes.size === 0) return indices;
    for (let index = 0; index < geographic.nodeCount; index += 1) {
      if (clusteredTypes.has(geographic.entityTypeAt(index))) indices.add(index);
    }
    return indices;
  }, [clusteredTypes, geographic]);

  const filteredHiddenIds = useMemo(() => {
    const hidden = new Set(hiddenIds ?? []);
    if (!geographic) return hidden;
    const admitted = new Set(entityTypes);
    for (let index = 0; index < geographic.nodeCount; index += 1) {
      if (
        entityTypes.length > 0 &&
        !admitted.has(geographic.entityTypeAt(index))
      ) {
        hidden.add(geographic.nodeIdAt(index));
        continue;
      }
    }
    return hidden;
  }, [entityTypes, geographic, hiddenIds]);

  const { objectStateResult, objectStates, replayAlerts } =
    useGeoReplaySidecars({
      projectId,
      graph: geographic,
      colorSelection,
      temporal,
      alerts: alertResult,
      liveRevision,
    });

  const mapStateLegendEntries = useMemo<readonly StateLegendEntry[]>(() => {
    if (
      colorSelection.kind !== "object_state" ||
      objectStateResult.legend.length === 0
    ) {
      return [];
    }
    const colors =
      objectStates?.colors ?? buildObjectStateColors(objectStateResult.legend);
    return objectStateResult.legend.map((row) => {
      const [red, green, blue] = colors.colorForRow(row);
      return {
        label: row.display_name,
        color: `rgb(${red} ${green} ${blue})`,
        count: row.count,
      };
    });
  }, [colorSelection.kind, objectStateResult.legend, objectStates?.colors]);

  const { heights: terrainElevations, groundRevision } =
    useGeoTerrainElevations(mapRef, geographic, bounds, mapReadyToken);

  // The scene answers for one replay instant, snapped to the last valid-time
  // membership boundary at or before the playhead. Between boundaries the
  // valid set cannot change, so playback's five-a-second playhead commits
  // collapse to the same snapped value and the scene rebuilds only when a
  // relationship actually starts or ends. Null when the artifact carries no
  // valid time at all -- a sensor deployment's map pays nothing for this.
  const sceneValidTimeBoundaries = useMemo(
    () =>
      geographic
        ? validTimeBoundaries(
            geographic.arrays.edgeValidFrom,
            geographic.arrays.edgeValidTo,
            geographic.arrays.nodeValidFrom,
            geographic.arrays.nodeValidTo,
          )
        : [],
    [geographic],
  );
  // The coloured property as it stood at the playhead, when the operator has
  // dragged into the past: without this a map coloured by wind speed shows
  // today's wind over yesterday's storm.
  const playheadValues = useGeoTimeSeriesAtPlayhead({
    projectId,
    graph: geographic,
    colorSelection,
    temporal,
    temporalAllTime,
  });
  const sceneAsOfEpochSeconds = useMemo(
    () =>
      temporalAllTime
        ? null
        : snapToValidTimeBoundary(
            sceneValidTimeBoundaries,
            temporal.playheadEpochSeconds,
          ),
    [sceneValidTimeBoundaries, temporal.playheadEpochSeconds, temporalAllTime],
  );

  // What the history says about the playhead, adopted a render late: the
  // history read sits below the scene it shapes, and the two cannot swap
  // places without the read losing the placed keys it filters marks by. One
  // state, so positions and absences always describe the same instant; a
  // playhead tick that changed neither keeps the scene.
  const [timeScene, setTimeScene] = useState<{
    positions: ReadonlyMap<string, GeoTrackPosition>;
    absent: ReadonlySet<string>;
  }>({ positions: EMPTY_POSITIONS, absent: EMPTY_ID_SET });
  const sceneHiddenIds = useMemo(
    () =>
      timeScene.absent.size === 0
        ? filteredHiddenIds
        : new Set([...filteredHiddenIds, ...timeScene.absent]),
    [filteredHiddenIds, timeScene.absent],
  );
  // The canvas is mounted only for a pane showing the map (the pane renders it
  // under its geographic view and nowhere else), so being mounted is the
  // signal. Waiting for the graph serialized the shapes read behind it.
  const zonesEnabled = Boolean(projectId);
  const shapeTypes = useGeoShapeTypes({ projectId, enabled: zonesEnabled });
  const zones = useGeoZones({
    projectId,
    enabled: zonesEnabled,
    entityTypes,
    // Same composite the alert layer refreshes on: a live tick re-reads the
    // shapes, and a binding change re-reads which types are drawable at all.
    refreshToken: liveRevision + bindingRevision * 1_000_000,
  });

  // Zones follow the same clock as the marks. A shape whose entity's window
  // excludes the instant is not drawn at all rather than dimmed: a polygon is
  // a statement about ground, and a faded expired warning area still reads as
  // a warning. Untimed shapes are unaffected, so a map of fences pays only
  // this walk.
  const drawableZoneStructures = useMemo(() => {
    const structures = zones.structures ?? [];
    const asOf = sceneAsOfEpochSeconds;
    if (asOf === null) return structures;
    const inWindow = structures.filter(
      (structure) =>
        !outsideValidWindow(structure.valid_from, structure.valid_to, asOf),
    );
    // The same array when nothing left the window, so a scrub over untimed
    // shapes does not rebuild the dot-suppression set below on every tick.
    return inWindow.length === structures.length ? structures : inWindow;
  }, [zones.structures, sceneAsOfEpochSeconds]);
  // An entity drawn as its own shape (a parcel, a road, a footprint) is
  // picked and coloured by that shape, so a dot at its centroid is the same
  // entity twice. With thousands of parcels and wetlands those dots bury the
  // shapes they stand for. Suppressed like a choropleth fill, not hidden: the
  // entity stays present for counts, search, selection and the zone colour.
  const zoneDrawnIds = useMemo(
    () => new Set(drawableZoneStructures.map((structure) => structure.entity_id)),
    [drawableZoneStructures],
  );

  // The entities a choropleth is colouring are the fills; a dot on top of
  // each would be the same fact twice. They stay PRESENT -- the region index
  // finds them by type, and hiding them would drop them from the counts --
  // so this is suppression, not hiding.
  //
  // A clustered type's entities are suppressed the same way, not hidden: they
  // stay present (counted, coloured, sized) and only the dot steps aside for
  // the bubble. Hiding them zeroed their radius AND colour, so when a bubble
  // resolved to a lone member at street zoom the member was drawn invisible
  // and the map went empty.
  const markSuppressedIds = useMemo(() => {
    const ids = new Set<string>();
    if (!geographic) return ids;
    if (regionsComposeMarks && regionEntityType) {
      for (let index = 0; index < geographic.nodeCount; index += 1) {
        if (geographic.entityTypeAt(index) === regionEntityType) {
          ids.add(geographic.nodeIdAt(index));
        }
      }
    }
    for (const index of clusteredNodeIndices) {
      ids.add(geographic.nodeIdAt(index));
    }
    for (const id of zoneDrawnIds) ids.add(id);
    return ids;
  }, [
    clusteredNodeIndices,
    geographic,
    regionEntityType,
    regionsComposeMarks,
    zoneDrawnIds,
  ]);

  // Until a project's first shapes are handed to MapLibre, the dots of the
  // types drawn as shapes are held back, so a parcel is not first painted as
  // a point at its centroid. By TYPE, since no ids are known yet; afterwards
  // only ``zoneDrawnIds`` applies, so an entity whose shape did not come back
  // gets its dot. Unknown shape types hold nothing.
  const shapeHold = useGeoShapeHold({
    enabled: zonesEnabled,
    structures: zones.structures,
  });
  const markSuppressedTypes = useMemo(() => {
    if (!shapeHold.holding || !shapeTypes) return undefined;
    const focus = new Set(entityTypes);
    return (entityType: string) =>
      shapeTypes.has(entityType) && (focus.size === 0 || focus.has(entityType));
  }, [entityTypes, shapeHold.holding, shapeTypes]);

  const scene = useMemo(
    () =>
      geographic
        ? buildGeoScene({
            graph: geographic,
            entityTypeColors,
            hiddenIds: sceneHiddenIds,
            markSuppressedIds,
            markSuppressedTypes,
            spotlightKeys,
            minMentionCount,
            sizeMetric,
            colorSelection,
            objectStates,
            colorValueOverrides: playheadValues.overrides ?? undefined,
            nodeElevations: terrainElevations,
            asOfEpochSeconds: sceneAsOfEpochSeconds,
            positionOverrides: timeScene.positions,
          })
        : null,
    // ``selectedNodeId`` is deliberately absent: the highlight is drawn by
    // the focus pass from the overlay id list, so rebuilding
    // every node buffer on a click would re-allocate the whole scene to
    // change one ring.
    [
      geographic,
      entityTypeColors,
      sceneHiddenIds,
      markSuppressedIds,
      markSuppressedTypes,
      spotlightKeys,
      minMentionCount,
      sizeMetric,
      colorSelection,
      objectStates,
      playheadValues.overrides,
      terrainElevations,
      sceneAsOfEpochSeconds,
      timeScene.positions,
    ],
  );

  // Relationship-type filter, applied to the edges the scene admitted. Kept
  // out of the node pass because an edge of an excluded type says nothing
  // about whether its endpoints belong on the map.
  const visibleEdges = useMemo(() => {
    if (!scene || !geographic || relationshipTypes.length === 0) {
      return scene?.visibleEdges ?? null;
    }
    const admitted = new Set(relationshipTypes);
    const codes = geographic.arrays.edgeRelationshipTypeCode;
    const next = new Uint8Array(scene.visibleEdges);
    for (let index = 0; index < next.length; index += 1) {
      if (next[index] !== 1) continue;
      const type = geographic.relationshipTypes[codes[index] ?? 0] ?? "";
      if (!admitted.has(type)) next[index] = 0;
    }
    return next;
  }, [geographic, relationshipTypes, scene]);

  // Gated on the mode rather than filtered out at draw time: an arc buffer is
  // built by walking every visible edge, so an aggregate map that discarded
  // the result afterwards would still pay for the whole pass on every scene.
  const arcs = useMemo(
    () =>
      geographic && scene && visibleEdges && drawsEntities && showRelationships
        ? buildGeoEvidenceArcs({
            graph: geographic,
            nodePositions: scene.nodePositions,
            visibleEdges,
            flattenElevation: true,
          })
        : null,
    [geographic, drawsEntities, scene, showRelationships, visibleEdges],
  );

  const summary = useMemo(
    () =>
      geographic
        ? geoPlacementSummary(geographic, { pending: windowPending })
        : null,
    [geographic, windowPending],
  );

  // The pane's selection, as one list. A region select answers with many ids,
  // so every consumer below treats selection as a set.
  const overlayIds = useMemo(
    () =>
      selectedNodeId
        ? [selectedNodeId, ...highlightedNodeIds]
        : [...highlightedNodeIds],
    [selectedNodeId, highlightedNodeIds],
  );

  // The neighbourhood, derived from the SELECTION and memoized on it. The
  // scene is untouched: a click allocates two byte masks and walks the edge
  // list, instead of rebuilding every node buffer to change what is bright.
  //
  // Only where links are drawn: the whole output of this pass is which arcs
  // and which dots recede, and an aggregate map has neither.
  const emphasis = useMemo(
    () =>
      geographic &&
      scene &&
      visibleEdges &&
      showRelationships &&
      overlayIds.length > 0 &&
      drawsEntities
        ? buildGeoEmphasis({
            graph: geographic,
            scene,
            selectedIds: overlayIds,
            visibleEdges,
          })
        : null,
    [
      geographic,
      drawsEntities,
      overlayIds,
      scene,
      showRelationships,
      visibleEdges,
    ],
  );

  // --- aggregate modes -----------------------------------------------------
  // Both are built ONLY while their mode is selected. The cluster index costs a
  // GeoJSON feature per placed entity, which at a 200k-node window is 200k
  // objects; making the points mode pay that on every filter change for a mode
  // it is not drawing would be the whole cost of the feature charged to the
  // people not using it.
  const clusterIndex = useMemo(() => {
    if (!scene || !clusterBubblesWanted(mapMode, clusteredNodeIndices.size)) return null;
    const rows = geoClusterRows(
      scene,
      zoneDrawnIds,
      mapMode === "clusters" ? undefined : clusteredNodeIndices,
      markSuppressedTypes,
      regionsComposeMarks ? regionEntityType : null,
    );
    return buildGeoClusterIndex(scene, rows);
  }, [clusteredNodeIndices, mapMode, scene, zoneDrawnIds, markSuppressedTypes, regionsComposeMarks, regionEntityType]);

  // The query, unlike the index, does run on the camera: which bubbles exist
  // is a function of where and how far out the operator is looking. It is a
  // bounded KD-tree range search over an index that is already built, not a
  // second clustering pass.
  //
  // Both inputs are quantized, and both for the same reason: the answer only
  // changes in steps, so the QUESTION has to be asked in steps or every frame
  // of a gesture produces a new result object and rebuilds the label
  // candidates, the declutter pass and all three cluster layers behind it.
  //
  //   - the zoom is floored, because Supercluster indexes whole levels and
  //     floors the query itself, so a wheel gesture's dozens of fractional
  //     steps were re-running the search for a bit-identical answer;
  //   - the box is snapped outward onto a grid an eighth of a viewport wide,
  //     so a small pan asks the identical question.
  //
  // The memo is keyed on the four snapped numbers rather than on the snapped
  // object, which is what makes the identity stable across a drag.
  const clusterZoom = Math.floor(viewState.zoom);
  const clusterBounds = snapGeoBounds(bounds, clusterZoom);
  const { minLon, minLat, maxLon, maxLat } = clusterBounds;
  const clusterFrame = useMemo(
    () =>
      geoClusterFrame(
        clusterIndex,
        { minLon, minLat, maxLon, maxLat },
        clusterZoom,
      ),
    [clusterIndex, clusterZoom, minLon, minLat, maxLon, maxLat],
  );
  // In points mode a bubble that no zoom can open -- members reported at one
  // coordinate -- stops being a bubble once the camera is close enough for a
  // fan to read as detail: its members are fanned out (``spiderfiedGroups``)
  // instead of the same count being redrawn at every deeper zoom, which is
  // what the operator saw as "the clusters never become points". Clusters
  // mode keeps every bubble, as it keeps every type, and opens one on click.
  const fanStuckClusters = mapMode === "points" && clusterZoom >= SPIDERFY_MIN_ZOOM;
  const { frame: drawnClusterFrame, stuck: stuckClusters } = useMemo(
    () =>
      fanStuckClusters
        ? partitionStuckClusters(clusterIndex, clusterFrame)
        : { frame: clusterFrame, stuck: EMPTY_STUCK_CLUSTERS },
    [clusterFrame, clusterIndex, fanStuckClusters],
  );
  // A bubble is a reading about a place, and the place has a height: the
  // drawn ground under it, like every node, not sea level or the camera
  // centre's plane. A frame is built the moment the camera moves, before the
  // elevation tiles for the new view have arrived, and MapLibre answers a
  // missing tile with 0; so the bubbles ask again every time the ground has
  // settled, not only when a node moved. When the answer is the same frame at
  // the same heights the previous object is returned, so a settle that moved
  // nothing does not rebuild the layer stack.
  const groundedClusterRef = useRef<{
    frame: GeoClusterFrame;
    grounded: GeoClusterFrame;
  } | null>(null);
  const groundedClusterFrame = useMemo(() => {
    void groundRevision;
    const map = mapRef.current;
    if (!map || drawnClusterFrame.bubbles.length === 0) return drawnClusterFrame;
    const previous = groundedClusterRef.current;
    // The fallback plane is read through its ref on purpose: it changes on
    // every camera tick, and a tick must not rebuild the bubbles.
    const grounded = groundedClusters(
      drawnClusterFrame,
      terrainGround(map),
      trackElevationFallbackRef.current,
      previous?.frame === drawnClusterFrame ? previous.grounded : null,
    );
    groundedClusterRef.current = { frame: drawnClusterFrame, grounded };
    return grounded;
  }, [drawnClusterFrame, groundRevision]);
  // The density surface is MAPLIBRE's, not deck's -- see ``geoHeatmapLayer`` for
  // why. It is therefore applied to the map as an effect rather than pushed
  // into the deck layer list, and it must re-run on style load: a style swap
  // (theme change) drops every layer we added to it, so the surface has to go
  // back on afterwards or the mode silently empties.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const apply = () => syncGeoHeatmap(map, scene, mapMode === "heat");
    apply();
    // ``idle`` for the same reason as the zones sync below: styledata fires
    // while the style is still loading and the sync returns early. This one has
    // been surviving on its dependencies changing later, which is luck.
    map.on("styledata", apply);
    map.on("idle", apply);
    return () => {
      map.off("styledata", apply);
      map.off("idle", apply);
    };
  }, [mapMode, mapReadyToken, scene]);

  const heatPointCount = useMemo(
    () => (scene && mapMode === "heat" ? placedNodeIndices(scene).length : 0),
    [mapMode, scene],
  );
  // On a keyed regions map the fills read the keyed entity's value from the
  // colour property the graph was fetched with; NaN is the format's "no
  // value", which leaves that region unfilled.
  const regionValueAt = useMemo(() => {
    if (!graph || graph.colorProperty?.kind !== "numeric") return null;
    const values = graph.arrays.nodeColorValue;
    return (index: number) => values[index] ?? Number.NaN;
  }, [graph]);
  const regions = useGeoRegions({
    mapRef,
    mapReadyToken,
    scene,
    active: mapMode === "regions",
    regionEntityType,
    valueAt: regionValueAt,
    level: regionLevel,
    zoom: viewState.zoom,
    theme,
    showCounts: regionCounts,
  });

  const labels = useMemo(() => {
    // Names belong to dots. The aggregate modes draw bubbles, a surface or
    // fills in their place, and a hundred names over a fill is a smear.
    if (!scene || !showLabels || !drawsEntities) return [];
    // The selection is pinned and the neighbourhood merely ranked. A focused
    // neighbour is named -- "what does this facility touch" is not answered by
    // an unlabelled dot at the far end of a link -- but pinning the whole
    // neighbourhood would draw hundreds of names unconditionally over a dense
    // metro, which is the smear this pass exists to prevent. What an operator
    // pointed AT is never dropped; what it happens to touch competes.
    //
    // Under a cluster map the priority set is the entities that stood alone.
    // They are the only ones on screen as themselves, so they are the only
    // ones a name can honestly point at -- and the ambient pass is off, or it
    // would scatter names for entities a bubble is standing in for.
    return buildGeoLabels({
      scene,
      pinnedIds: [...overlayIds, ...actionableEntityIds],
      priorityIds: emphasis?.neighbourIds,
      priorityIndices: clusterFrame.singletonIndices,
      includeAmbient: drawsEntities,
    });
  }, [
    actionableEntityIds,
    clusterFrame,
    emphasis,
    drawsEntities,
    overlayIds,
    scene,
    showLabels,
  ]);

  // The camera the declutter runs against, rounded to a grid. Quantized for
  // the reason the zoom alone already was -- a gesture must not re-upload the
  // label glyphs every frame -- but it now has to carry the WHOLE camera,
  // because a pitched view's overlaps are not invariant under panning or
  // rotation. The snapping of every dimension, zoom included, is the
  // quantizer's job rather than this call site's.
  const labelCamera = quantizeGeoLabelCamera({
    longitude: viewState.longitude,
    latitude: viewState.latitude,
    zoom: viewState.zoom,
    pitch: viewState.pitch ?? 0,
    bearing: viewState.bearing ?? 0,
    width: size.width,
    height: size.height,
  });
  // Destructured, because the memo below MUST be keyed on the snapped numbers
  // rather than on the snapped object -- the same rule the cluster query
  // above states. Quantizing is what makes the answer change in steps;
  // depending on the object would hand the memo a fresh identity on every
  // frame of a drag anyway, so the declutter would rerun, return a new array,
  // and re-upload every glyph -- exactly the cost the quantization exists to
  // avoid, silently reintroduced one indirection later.
  const {
    longitude: labelLon,
    latitude: labelLat,
    zoom: labelZoom,
    pitch: labelPitch,
    bearing: labelBearing,
  } = labelCamera;

  // Which of those candidates actually fit, from where the camera stands,
  // without landing on each other. Split from the candidate memo on purpose:
  // choosing candidates is a top-K over every node in the window and must not
  // run on the camera, while this is a walk over at most a few hundred boxes
  // and must.
  const visibleLabels = useMemo(
    () =>
      declutterGeoLabels(labels, {
        longitude: labelLon,
        latitude: labelLat,
        zoom: labelZoom,
        pitch: labelPitch,
        bearing: labelBearing,
        width: size.width,
        height: size.height,
      }),
    [
      labels,
      labelLon,
      labelLat,
      labelZoom,
      labelPitch,
      labelBearing,
      size.width,
      size.height,
    ],
  );

  // --- camera --------------------------------------------------------------
  const fitBounds = useMemo(
    () => (geographic ? geoNodeBounds(geographic) : null),
    [geographic],
  );
  // One fit per project and per explicit refit (see ``geoArtifactFitKey``);
  // when there was nothing placed to fit, the hook leaves the key unrecorded,
  // so the first placed artifact still frames itself.
  const fitSignature = geographic ? geoArtifactFitKey(projectId, fitToken) : null;
  useGeoCameraFit({
    bounds: fitBounds,
    signature: fitSignature,
    size,
    // Two levels short of the camera's ceiling, so a fit always leaves room to
    // push in further on whatever it framed.
    maxZoom: GEO_MAX_ZOOM - 2,
    fittedSignatureRef,
    setViewState,
  });

  // Report the settled viewport, debounced, so a pan issues one request
  // instead of one per frame.
  useEffect(() => {
    if (!onViewportChange || size.width === 0) return;
    const timer = window.setTimeout(() => {
      onViewportChange(bounds, viewState.zoom);
    }, 180);
    return () => window.clearTimeout(timer);
  }, [onViewportChange, bounds, viewState.zoom, size.width]);

  // Hovering a link is how an analyst interrogates it. On a supply map the
  // difference between a sourced dependency and a model guess is the whole
  // point of the evidence split, so the readout names the relationship AND its
  // evidence class. Kept in its own state and drawn in DOM: a hover changes no
  // layer, so the arc buffers are never rebuilt by moving the mouse.
  const handleArcHover = useCallback(
    (hover: GeoArcHover | null) => {
      setArcHover(hover && geographic ? { hover, graph: geographic } : null);
    },
    [geographic],
  );

  const hoveredEdge = useMemo(() => {
    if (!arcHover || !geographic || arcHover.graph !== geographic) return null;
    const { edgeIndex } = arcHover.hover;
    if (edgeIndex < 0 || edgeIndex >= geographic.edgeCount) return null;
    const arrays = geographic.arrays;
    const relationship =
      geographic.relationshipTypes[
        arrays.edgeRelationshipTypeCode[edgeIndex] ?? 0
      ] ?? "related to";
    // Same rule as the arc split: with no evidence array the class is
    // undisclosed, never reported as sourced.
    const disclosed = arrays.edgeEvidenceClass.length >= geographic.edgeCount;
    const evidence = !disclosed
      ? i18nT(UNCLASSIFIED_LABEL)
      : arrays.edgeEvidenceClass[edgeIndex] === EVIDENCE_CLASS_SOURCE_BACKED
        ? i18nT(SOURCE_BACKED_LABEL)
        : i18nT(MODEL_INFERRED_LABEL);
    return {
      relationship,
      evidence,
      source: geographic.nodeLabelAt(arrays.edgeSourceIndex[edgeIndex] ?? 0),
      target: geographic.nodeLabelAt(arrays.edgeTargetIndex[edgeIndex] ?? 0),
      x: arcHover.hover.x,
      y: arcHover.hover.y,
    };
  }, [arcHover, geographic, i18nT]);

  const {
    ready: basemapReady,
    style: mapStyle,
    requestPrefix,
    onRequestFailed,
    graticule: graticuleLayer,
    unavailable: basemapUnavailable,
    unavailableDetail: basemapUnavailableDetail,
    styleFault,
    terrainUnavailable,
    terrainUnavailableDetail,
  } = useGeoBasemap({
    projectId,
    theme,
    basemapStyle,
    placeLabels,
    placeLabelSize,
    viewState,
    size,
  });

  const drawingLayers = drawing?.layers ?? null;
  const drawingMode = drawing?.mode ?? "pan";
  const drawingHandlers = drawing?.handlers ?? null;
  const drawingCursor = drawing?.cursorStyle ?? null;
  // Read as primitives: the drawing hook returns a fresh overrides object on
  // every render, and handing Deck a new controller object each time would
  // churn the controller mid-gesture.
  const dragPan =
    (drawing?.controllerOverrides.dragPan ?? true) && !annotationDragging;
  const dragHandlers = useMemo(() => {
    if (!annotationDragHandlers)
      return drawingMode === "pan" ? null : drawingHandlers;
    return {
      onClick: (info: GeoPointerInfo) =>
        annotationDragHandlers.onClick(info) ||
        drawingHandlers?.onClick(info) ||
        false,
      onHover: (info: GeoPointerInfo) => {
        annotationDragHandlers.onHover(info);
        drawingHandlers?.onHover(info);
      },
      onDragStart: (info: GeoPointerInfo) =>
        annotationDragHandlers.onDragStart(info) ||
        drawingHandlers?.onDragStart(info) ||
        false,
      onDrag: (info: GeoPointerInfo) =>
        annotationDragHandlers.onDrag(info) ||
        drawingHandlers?.onDrag(info) ||
        false,
      onDragEnd: (info: GeoPointerInfo) =>
        annotationDragHandlers.onDragEnd(info) ||
        drawingHandlers?.onDragEnd(info) ||
        false,
    };
  }, [annotationDragHandlers, drawingHandlers, drawingMode]);
  const doubleClickZoom = drawing?.controllerOverrides.doubleClickZoom ?? true;

  // --- ground elevation ----------------------------------------------------
  // Sampled marks carry absolute DEM elevation and need no model translation:
  // deck's MapLibre adapter already incorporates terrain in the camera. Marks
  // and tracks that still have z=0 use the camera-centre terrain plane until a
  // local sample exists. See ``geoElevation`` for the shared contract.
  const knownElevationMatrix = useMemo(
    () => geoElevationModelMatrix(scenePlaneMetres) as number[],
    [scenePlaneMetres],
  );
  // Tracks do not carry a sampled ground-elevation attribute. Giving their
  // zero-altitude vertices the entity matrix once the placement elevation pass
  // completes subtracts the scene plane and buries the route under terrain.
  // Keep moving assets on the camera's ground plane until the track contract
  // itself carries elevation.
  const trackModelMatrix = useMemo(
    () => geoFlatPlaneMatrix(scenePlaneMetres) as number[],
    [scenePlaneMetres],
  );
  // The same road structures feed MapLibre and the route-alert overlay. Keep
  // this read beside the alert layer so a route alert can color the corridor
  // instead of falling back to a point halo.
  // Every request MapLibre may make on this project's behalf: the basemap
  // proxy and, beside it, the overlay proxy.
  const mapRequestPrefixes = useMemo(
    () => [requestPrefix, geoOverlayProjectPrefix(projectId)],
    [projectId, requestPrefix],
  );
  const overlayCatalogue = useGeoOverlays({
    projectId,
    enabled: Boolean(geographic),
    live: overlays.length > 0,
  });

  // Alert rows do not yet carry their own DEM value, so their z=0 vertices use
  // the same interim local plane as tracks. This keeps the ring and an
  // unsampled mark together; sampled entity marks carry their DEM height.
  const alertElevation = useCallback(
    (alert: GeoAlertOnMap) => {
      const index = alert.entity_id
        ? scene?.getNodeIndexById(alert.entity_id)
        : undefined;
      if (index !== undefined && scene?.nodeElevationKnown[index] === 1) {
        return scene.nodePositions[index * 3 + 2] ?? scenePlaneMetres;
      }
      return scenePlaneMetres;
    },
    [scene, scenePlaneMetres],
  );
  // Terrain sampling walks every vertex in every visible trajectory. Keep the
  // sampler stable across replay and camera updates so neither a semantic tick
  // nor a zoom gesture resamples thousands of unchanged road vertices. The
  // fallback lives in a ref because it may change without changing the route
  // geometry that this callback helps memoize.
  const trackElevationAt = useCallback(
    ([longitude, latitude]: [number, number]) => {
      return (
        sampleTerrainElevation(mapRef.current, [longitude, latitude]) ??
        trackElevationFallbackRef.current
      );
    },
    [],
  );
  const alertLayers = useGeoAlertLayers(
    replayAlerts.alerts,
    viewState.zoom,
    knownElevationMatrix,
    alertElevation,
    zones.structures ?? undefined,
    trackModelMatrix,
    trackElevationAt,
    terrainReadyRevision,
  );
  const imageryFrame = useMemo(
    () => selectGeoImageryFrame(imageryFrames, temporal),
    [imageryFrames, temporal],
  );
  const imageryLayer = useMemo(
    () =>
      showImagery
        ? createGeoImageryLayer(imageryFrame, trackModelMatrix)
        : null,
    [imageryFrame, showImagery, trackModelMatrix],
  );
  const imageryControl = onShowImageryChange ? (
    <GeoImageryControl
      enabled={showImagery}
      available={imageryFrames.length > 0}
      onChange={onShowImageryChange}
    />
  ) : null;

  // --- entity-type icons ---------------------------------------------------
  // Which types declare one is the ontology's business and is fetched once per
  // pane; whether they are DRAWN as icons right now is a rendering decision
  // that depends on the camera and on how many there are. The two are
  // deliberately separate: the declarations do not change with the viewport.

  const handleSelectSceneIndex = useCallback(
    (sceneIndex: number) => {
      if (!scene || !onSelectNode || drawingMode === "draw") return;
      onSelectNode(scene.getNodeId(sceneIndex));
    },
    [drawingMode, onSelectNode, scene],
  );

  const routeEntityId =
    actionPreview?.actionEntityId ??
    (selectedNodeId
      ? (actionTargetEntityIds?.get(selectedNodeId) ?? selectedNodeId)
      : null);
  const selectedRoutePlan = useGeoSelectedRoutePlan(
    projectId,
    routeEntityId,
    liveRevision,
    selectedEntity?.properties.route_plan ??
      selectedEntity?.properties.planned_route,
  );
  const selectedRouteState = geoRouteStatePresentation(
    routeEntityId,
    objectStateResult.states,
    objectStateResult.legend,
    objectStates?.colors,
  );
  const courseOfActions = useGeoCourseOfActions(
    routeEntityId,
    selectedRoutePlan,
    trackModelMatrix,
    actionPreview,
    selectedRouteState?.color,
  );

  // Observed motion and valid-time locations. Points only, for the same reason
  // the icons are: the aggregate modes draw a bubble or a density surface
  // instead of individual entities, and a trajectory belongs to one asset.
  const sceneKeys = useMemo(
    () => (scene ? placedPositionKeys(scene) : EMPTY_KEY_MAP),
    [scene],
  );
  const sceneDrawsEntity = useCallback(
    (entityId: string) => {
      if (!scene) return false;
      const index = scene.getNodeIndexById(entityId);
      return index !== undefined && isNodePlaced(scene, index);
    },
    [scene],
  );
  // One colour per mark for the layers, the fan and the key: a dated place
  // wears its entity's colour, so a person never reads as two things.
  const datedPlaceSource = useMemo(
    () => ({ scene, graph: geographic, colorSelection }),
    [colorSelection, geographic, scene],
  );
  const markFill = useMemo(
    () => geoAssetMarkFill(theme, datedPlaceSource),
    [datedPlaceSource, theme],
  );
  const tracks = useGeoTracks({
    projectId,
    theme,
    markFill,
    // The history is read in every mode: at the playhead it puts each entity
    // where it was, and bubbles, the density surface and region counts all
    // read that scene. Only the mark and trail LAYERS are points-only, since
    // the aggregate modes exist to replace one dot per entity.
    enabled: Boolean(geographic),
    placedPositionKeys: sceneKeys,
    sceneDraws: sceneDrawsEntity,
    hiddenEntityIds: filteredHiddenIds,
    drawLayers: Boolean(graph) && drawsEntities,
    temporal,
    live,
    allTime: temporalAllTime,
    onRecordedTimeDomain,
    showTrails,
    refreshToken: liveRevision + bindingRevision * 1_000_000,
    projectedScene: courseOfActions.projectedScene,
    // A moving asset selects the same way a facility does. Its entity id comes
    // straight off the trail rather than through the scene, because a mark
    // is drawn for an asset the scene is NOT drawing: one with no placement
    // row, or every place of one in the all-time view.
    //
    // While drawing, a click is a corner of the region being traced -- the
    // same rule the dots, the bubbles and the buildings follow.
    onSelectEntity:
      onSelectNodeProp && drawingMode !== "draw"
        ? onSelectTrackMark
        : undefined,
    iconByType,
    zoom: viewState.zoom,
    // A flat camera-centre plane visibly shifts a route away from its road at
    // pitch. Sample each road vertex from MapLibre's DEM instead; the fallback
    // is still the current plane while a terrain tile is loading.
    modelMatrix: trackModelMatrix,
    elevationAt: trackElevationAt,
    elevationRevision: terrainReadyRevision,
  });

  // Dated places of entities the map build does not have yet are counted on
  // their type's row, so the key counts every entity the map shows.
  const keyWithDatedPlaces = useMemo(
    () =>
      colorLegendWithDatedPlaces(
        colorLegend,
        geoDatedPlaceKeyCounts(tracks.marks, datedPlaceSource),
      ),
    [colorLegend, datedPlaceSource, tracks.marks],
  );

  useEffect(() => {
    setTimeScene((previous) =>
      samePositionOverrides(previous.positions, tracks.scenePositions) &&
      sameIdSet(previous.absent, tracks.absentEntityIds)
        ? previous
        : { positions: tracks.scenePositions, absent: tracks.absentEntityIds },
    );
  }, [tracks.absentEntityIds, tracks.scenePositions]);

  // A mark and a stored placement are two candidate positions for the SAME
  // object. While a mark is drawn (the all-time view, or an entity the
  // scene cannot draw) it is the answer, so remove the static origin from
  // every static mark family. At one instant a drawn entity is moved in the
  // scene instead and this set is empty for it.
  const staticHiddenIds = useMemo(
    () => new Set([...filteredHiddenIds, ...tracks.positionedEntityIds]),
    [filteredHiddenIds, tracks.positionedEntityIds],
  );

  // --- spiderfy ------------------------------------------------------------
  // Which stacks are fanned is decided HERE, before the icon and disc layers
  // are built, because a fanned member's original mark is suppressed in every
  // scene-derived layer: the proxies REPLACE the stack. Drawn over the stack
  // instead, the fan read as satellite crumbs around a blob — the original
  // full-size marks (and the selected node's focus emphasis) swamped it.
  const [spiderfiedCluster, setSpiderfiedCluster] = useState<{
    clusterId: number;
    members: SpiderfyMember[];
    anchor: GeoMarkPosition;
  } | null>(null);
  // Snapped like ``clusterBounds`` and keyed on the snapped SCALARS: the raw
  // viewport box gets a new identity on every frame of a gesture, and this
  // memo sits upstream of the icon-marks and node-attribute rebuilds — churn
  // here is exactly the per-frame typed-array copying the quantization
  // pattern in this file exists to prevent.
  const spiderfySnapZoom = Math.floor(labelZoom);
  const spiderfyBounds = snapGeoBounds(bounds, spiderfySnapZoom);
  const {
    minLon: spiderfyMinLon,
    minLat: spiderfyMinLat,
    maxLon: spiderfyMaxLon,
    maxLat: spiderfyMaxLat,
  } = spiderfyBounds;
  const spiderfiedGroups = useMemo<SpiderfyGroup[] | null>(() => {
    if (!scene) return null;
    // An entity drawn as a mark elsewhere (all time) must not also fan out
    // as a placed proxy: the mark is the position being shown.
    const withoutTracked = (group: SpiderfyGroup): SpiderfyGroup | null => {
      const members = group.members.filter(
        (member) => !tracks.positionedEntityIds.has(member.entityId),
      );
      return members.length >= 2 ? { ...group, members } : null;
    };
    if (mapMode === "clusters") {
      if (!spiderfiedCluster) return null;
      const group = withoutTracked({
        members: spiderfiedCluster.members,
        anchor: spiderfiedCluster.anchor,
      });
      return group ? [group] : null;
    }
    if (mapMode !== "points") return null;
    // A clustered type's bubble the operator clicked open, at any zoom: the
    // bubbles of a clustered type are not dots, so the coincident-stack scan
    // below never sees their members, and without this the click did nothing.
    const clicked = spiderfiedCluster
      ? withoutTracked({
          members: spiderfiedCluster.members,
          anchor: spiderfiedCluster.anchor,
        })
      : null;
    if (labelZoom < SPIDERFY_MIN_ZOOM) return clicked ? [clicked] : null;
    // Bubbles no zoom can open, fanned without a click (``stuckClusters``).
    const stuckGroups = stuckClusters
      .filter((cluster) => cluster.clusterId !== spiderfiedCluster?.clusterId)
      .map((cluster) =>
        withoutTracked({
          members: sceneMembers(scene, cluster.nodeIndices),
          anchor: cluster.position,
        }),
      )
      .filter((group): group is SpiderfyGroup => group !== null);
    const bounds = {
      minLon: spiderfyMinLon,
      minLat: spiderfyMinLat,
      maxLon: spiderfyMaxLon,
      maxLat: spiderfyMaxLat,
    };
    // Placed dots and location-history marks stack together: one fan per
    // coordinate, whichever pipeline drew the members.
    const visible = groupsInBounds(
      spiderfyStacks([
        ...placedMembers(scene).filter(
          (member) => !tracks.positionedEntityIds.has(member.entityId),
        ),
        ...markMembers(tracks.marks, markFill),
      ]),
      bounds,
    );
    const groups = [...(clicked ? [clicked] : []), ...stuckGroups, ...visible];
    return groups.length > 0 ? groups : null;
  }, [
    labelZoom,
    mapMode,
    scene,
    spiderfiedCluster,
    stuckClusters,
    spiderfyMinLon,
    spiderfyMinLat,
    spiderfyMaxLon,
    spiderfyMaxLat,
    markFill,
    tracks.marks,
    tracks.positionedEntityIds,
  ]);
  const spiderfiedEntityIds = useMemo<ReadonlySet<string>>(
    () =>
      spiderfiedGroups
        ? spiderfiedMemberEntityIds(spiderfiedGroups)
        : EMPTY_ID_SET,
    [spiderfiedGroups],
  );
  // Fanned history marks are hidden at build time, from this render's
  // membership: the hook's marks decide the fan, and the fan decides the
  // layers, with no state round-trip between them.
  const trackFrame = useMemo(
    () =>
      tracks.frameLayersAt && spiderfiedEntityIds.size > 0
        ? tracks.frameLayersAt(
            temporal.playheadEpochSeconds,
            spiderfiedEntityIds,
          )
        : { trailLayers: tracks.trailLayers, markLayers: tracks.markLayers },
    [spiderfiedEntityIds, temporal.playheadEpochSeconds, tracks],
  );
  const trackFrameAt = useMemo(
    () =>
      tracks.frameLayersAt
        ? (at: number) => tracks.frameLayersAt!(at, spiderfiedEntityIds)
        : null,
    [spiderfiedEntityIds, tracks],
  );
  const spiderfiedIndices = useMemo<ReadonlySet<number>>(
    () =>
      spiderfiedGroups
        ? spiderfiedMemberIndices(spiderfiedGroups)
        : EMPTY_INDEX_SET,
    [spiderfiedGroups],
  );
  // Fanned members lose their glyphs too, not just their discs: an icon left
  // at the anchor would duplicate the proxy standing in for it.
  const iconHiddenIds = useMemo(
    () =>
      spiderfiedEntityIds.size === 0
        ? staticHiddenIds
        : new Set([...staticHiddenIds, ...spiderfiedEntityIds]),
    [spiderfiedEntityIds, staticHiddenIds],
  );

  const staticIconIndices = useMemo(
    () =>
      scene && drawsEntities
        ? placedNodeIndices(scene).filter(
            (index) => (scene.nodeMarkRadii[index] ?? 0) > 0,
          )
        : [],
    [scene, drawsEntities],
  );
  const iconCandidateIndices = useMemo(() => {
    if (!scene || !clusterBubblesWanted(mapMode, clusteredNodeIndices.size))
      return staticIconIndices;
    const singletons = groundedClusterFrame.singletonIndices.filter(
      (index) => (scene.nodeRadii[index] ?? 0) > 0,
    );
    return singletons.length
      ? [...staticIconIndices, ...singletons]
      : staticIconIndices;
  }, [
    scene,
    mapMode,
    clusteredNodeIndices,
    groundedClusterFrame,
    staticIconIndices,
  ]);

  const {
    layers: iconLayers,
    discData: iconSuppressedDiscData,
    suppressedIndices: iconSuppressedIndices,
    fault: iconFault,
  } = useGeoIconMarks({
    scene,
    hiddenIds: iconHiddenIds,
    iconByType,
    zoom: viewState.zoom,
    // Cluster singletons are individual entities; bubble members are excluded.
    enabled: drawsEntities || mapMode === "clusters",
    indices: iconCandidateIndices,
    onSelectIndex:
      onSelectNodeProp && drawingMode !== "draw"
        ? handleSelectSceneIndex
        : undefined,
    knownModelMatrix: knownElevationMatrix,
    unknownModelMatrix: trackModelMatrix,
    theme,
  });

  const trajectorySuppressedIndices = useMemo(() => {
    const suppressed = new Set(iconSuppressedIndices);
    for (const index of spiderfiedIndices) suppressed.add(index);
    if (!scene) return suppressed;
    for (const entityId of tracks.positionedEntityIds) {
      const index = scene.getNodeIndexById(entityId);
      if (index !== undefined) suppressed.add(index);
    }
    return suppressed;
  }, [
    iconSuppressedIndices,
    scene,
    spiderfiedIndices,
    tracks.positionedEntityIds,
  ]);

  const staticNodeData = useMemo(
    () =>
      scene
        ? geoNodeDataSuppressingEntityIds(
            scene,
            geoNodeDataSuppressingEntityIds(
              scene,
              iconSuppressedDiscData ?? scene.nodeAttributes,
              tracks.positionedEntityIds,
            ),
            spiderfiedEntityIds,
          )
        : null,
    [
      iconSuppressedDiscData,
      scene,
      spiderfiedEntityIds,
      tracks.positionedEntityIds,
    ],
  );

  // Pushed into the style whenever the answer or the theme changes, AND AGAIN
  // ON ``styledata``, exactly as the heat surface is -- see that effect for the
  // shared reason: ``syncGeoZones`` returns early while the style is still
  // loading, and a style swap drops every layer we added to it.
  //
  // Without the listener this regressed the moment the fetch became correct.
  // While zones were fetched per viewport, ``zones.structures`` changed on
  // every camera move, so the effect re-ran until one attempt happened to find
  // a loaded style -- the retry was accidental and it was doing the work. The
  // world-box fetch produces ONE stable answer, so there is exactly one attempt
  // and it loses the race: no source, no layer, and a 200 in the network tab.
  // A zone wears the colour of the mark its entity would have drawn, read
  // from the scene's own fill buffer so the two can never disagree. Hidden
  // (alpha 0) reads as "no colour", and the zone falls back to its kind.
  const zoneEntityColor = useMemo<ZoneEntityColor | undefined>(() => {
    if (!scene) return undefined;
    const fills = scene.nodeFillColors;
    return (entityId) => {
      const index = scene.getNodeIndexById(entityId);
      if (index === undefined) return null;
      const offset = index * 4;
      return [
        fills[offset]!,
        fills[offset + 1]!,
        fills[offset + 2]!,
        fills[offset + 3]!,
      ];
    };
  }, [scene]);
  const {
    flatStructures: flatZoneStructures,
    zoneColor,
    layer: extrudedZoneLayer,
  } = useGeoExtrudedZones({
    mapRef,
    structures: drawableZoneStructures,
    groundRevision,
    scenePlaneMetres,
    entityColor: zoneEntityColor,
    onSelect:
      onSelectNodeProp && drawingMode !== "draw" ? onSelectNode : undefined,
  });
  const { holding: holdingShapes, release: releaseShapeHold } = shapeHold;
  useEffect(() => {
    const map = mapRef.current;
    if (import.meta.env.DEV) {
      // DEV ONLY: the same reasoning as ``__lodgeGeoMap``. Whether this effect
      // ran, and with what, is otherwise unobservable from outside.
      (window as unknown as Record<string, unknown>).__lodgeGeoZones = {
        mapPresent: Boolean(map),
        // What is DRAWN, which after the clock filter is not the same number
        // as what was fetched: a probe reporting the fetched count would say
        // the effect ran with shapes the map does not have.
        structures: drawableZoneStructures.length,
        styleLoaded: map ? map.isStyleLoaded() : null,
      };
    }
    if (!map) return;
    const answered = zones.structures !== null;
    const apply = () => {
      // The first answer handed to MapLibre ends the dot hold and fades the
      // shapes in. An answer with nothing flat to draw (raised shapes only, or
      // a failed read's []) ends it at once.
      const firstAnswer = answered && holdingShapes;
      if (syncGeoZoneAnswer(map, flatZoneStructures, theme, zoneColor, firstAnswer)) {
        releaseShapeHold();
      }
      // A style swap drops the source and every mark with it. Re-marking an
      // already-marked shape is a no-op, so this is safe on every pass.
      markGeoZone(map, "selected", null, markedZonesRef.current.selected);
      markGeoZone(map, "hover", null, markedZonesRef.current.hover);
    };
    apply();
    // BOTH events, and ``idle`` is the one that actually lands it. ``styledata``
    // fires DURING style loading, when ``isStyleLoaded()`` is still false and
    // the sync returns early -- measured: the effect ran with the fence in hand
    // and a style that was not ready, and no styledata retry ever found one.
    // ``idle`` fires when the map has settled, which is the first moment the
    // style is guaranteed loaded.
    map.on("styledata", apply);
    map.on("idle", apply);
    return () => {
      map.off("styledata", apply);
      map.off("idle", apply);
    };
  }, [
    mapReadyToken,
    theme,
    drawableZoneStructures,
    flatZoneStructures,
    holdingShapes,
    releaseShapeHold,
    zoneColor,
    zones.structures,
  ]);
  // Raster overlays, placed against the zones by draw order. Same two
  // listeners as the zones and for the same reason: a style swap drops every
  // layer, and ``idle`` is the first moment the style is guaranteed loaded.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    const playhead = temporalAllTime ? null : temporal.playheadEpochSeconds;
    const apply = () =>
      syncGeoOverlays(map, projectId, overlayCatalogue, overlays, playhead);
    apply();
    map.on("styledata", apply);
    map.on("idle", apply);
    return () => {
      map.off("styledata", apply);
      map.off("idle", apply);
    };
  }, [
    mapReadyToken,
    mapRef,
    overlayCatalogue,
    overlays,
    projectId,
    temporal.playheadEpochSeconds,
    temporalAllTime,
  ]);

  // Building geometry remains off until this pane has a geographic artifact.
  const {
    layer: tiles3dLayer,
    attribution: tiles3dAttributionLine,
    unavailable: tiles3dUnavailable,
    unavailableDetail: tiles3dUnavailableDetail,
    pickNotice: tiles3dPickNotice,
  } = useGeoTiles3d({
    projectId,
    set: DEFAULT_TILES3D_SET,
    theme,
    enabled: Boolean(geographic),
    onSelectNode:
      drawingMode === "draw" || !onSelectNodeProp ? undefined : onSelectNode,
  });
  const siteModels = useGeoSiteModels(projectId, theme);
  const focusSelectedSiteModel = useCallback(() => {
    if (!selectedNodeId || !scene) return;
    const index = scene.getNodeIndexById(selectedNodeId);
    if (index == null) return;
    const offset = index * 3;
    mapRef.current?.easeTo({
      center: [scene.nodePositions[offset]!, scene.nodePositions[offset + 1]!],
      zoom: 18.25,
      pitch: 58,
      bearing: -28,
      duration: 650,
      essential: true,
    });
  }, [scene, selectedNodeId]);
  const siteModelControl = (
    <GeoSiteModelControl
      projectId={projectId}
      selectedNodeId={selectedNodeId}
      models={siteModels.models}
      loading={siteModels.loading}
      onRefresh={siteModels.refresh}
      onFocus={focusSelectedSiteModel}
    />
  );

  // Layer families memoize independently so camera movement does not rebuild
  // and re-upload unchanged node buffers.
  const arcLayers = useMemo(() => {
    if (!arcs) return null;
    const base = createGeoEvidenceLayers({
      arcs,
      theme,
      onHoverEdge: handleArcHover,
      modelMatrix: trackModelMatrix,
    });
    if (!emphasis || !geographic || !scene) return base as unknown as Layer[];
    const focusArcs = buildGeoEvidenceArcs({
      graph: geographic,
      nodePositions: scene.nodePositions,
      visibleEdges: emphasis.focusEdges,
      flattenElevation: true,
    });
    // The focused arcs are deliberately unpickable: the dimmed base layers
    // underneath hold the SAME geometry and still resolve a hover to the right
    // edge index, so the readout keeps working over a highlighted link.
    const focus = createGeoEvidenceLayers({
      arcs: focusArcs,
      theme,
      modelMatrix: trackModelMatrix,
    }).map((layer) =>
      layer.clone({
        id: `${layer.id}-focus`,
        getWidth:
          typeof layer.props.getWidth === "number"
            ? layer.props.getWidth * FOCUS_ARC_WIDTH_SCALE
            : layer.props.getWidth,
      }),
    );
    return [
      ...base.map((layer) => layer.clone({ opacity: FOCUS_DIM_OPACITY })),
      ...focus,
    ] as unknown as Layer[];
  }, [
    arcs,
    emphasis,
    geographic,
    handleArcHover,
    trackModelMatrix,
    scene,
    theme,
  ]);

  // Snapped zoom (the label camera's) is what keeps downstream memos from
  // rebuilding per frame of a gesture; a scalar needs no memo of its own.
  const dotRadiusScale = geoDotRadiusScale(labelZoom);

  const nodeLayers = useMemo(() => {
    if (!scene) return null;
    // The aggregate modes draw their own marks and their own selection is
    // handled below; the only thing carried over from here would be a full
    // 200k-dot layer under a surface that exists to replace it.
    // NO SELECTION RING. The aggregate modes draw their own marks, and a ring
    // over a cluster bubble was the least useful copy of it.
    if (!drawsEntities) return null;
    const source = staticNodeData ?? scene.nodeAttributes;
    const built: Layer[] = [];
    for (const [known, modelMatrix, suffix] of [
      [true, knownElevationMatrix, "known"],
      [false, trackModelMatrix, "unknown"],
    ] as const) {
      const baseNodes = createGeoNodeLayer({
        scene,
        id: `${GEO_NODE_LAYER_ID}-${suffix}`,
        data: geoNodeDataForElevation(scene, source, known),
        modelMatrix,
        radiusScale: dotRadiusScale,
        onClick:
          onSelectNodeProp && drawingMode !== "draw"
            ? (index) => onSelectNode(scene.getNodeId(index))
            : undefined,
      }) as unknown as Layer;
      built.push(
        emphasis ? baseNodes.clone({ opacity: FOCUS_DIM_OPACITY }) : baseNodes,
      );
      if (emphasis) {
        built.push(
          baseNodes.clone({
            id: `${GEO_NODE_LAYER_ID}-${suffix}-focus`,
            data: buildGeoFocusNodeData(
              scene,
              emphasis.focusNodes,
              trajectorySuppressedIndices,
              known,
            ) as never,
            pickable: false,
            onClick: undefined,
          }),
        );
      }
    }
    // NO SELECTION RING HERE EITHER. It drew a circle around every selected and
    // highlighted mark, and on a map where the mark is already a glyph the ring
    // read as visual noise rather than as emphasis -- reported, in those terms.
    // Selection is still legible without it: the focus pass dims everything
    // outside the selected neighbourhood and redraws the focused marks at full
    // strength, which is a stronger signal than an outline and does not add a
    // second shape on top of the one being pointed at.
    return built;
    // ``theme`` left the deps with the labels: the dots take their colours
    // from the packed artifact, so nothing here reads it any more.
  }, [
    dotRadiusScale,
    drawingMode,
    emphasis,
    drawsEntities,
    knownElevationMatrix,
    onSelectNode,
    onSelectNodeProp,
    scene,
    staticNodeData,
    trackModelMatrix,
    trajectorySuppressedIndices,
  ]);

  // Clicking a bubble opens it: the camera goes to the zoom at which
  // Supercluster splits that cluster, centred on it. An operator drilling into
  // a count has asked "which ones", and the only honest answer a bubble can
  // give is to stop being one.
  const handleExpandCluster = useCallback(
    (clusterId: number, position: GeoMarkPosition) => {
      const zoom = geoClusterExpansion(clusterIndex, clusterId);
      if (zoom == null) return;
      if (zoom > GEO_MAX_ZOOM && clusterIndex) {
        // Supercluster's coincident-members signal: no zoom level will ever
        // split this bubble, so the honest answer to "which ones" is a
        // spiderfied fan-out of its members, toggled by re-click.
        setSpiderfiedCluster((current) => {
          if (current?.clusterId === clusterId) return null;
          let indices: number[] = [];
          try {
            indices = clusterIndex
              .getLeaves(clusterId, Infinity as unknown as number)
              .map((leaf) => leaf.properties.nodeIndex);
          } catch {
            return current;
          }
          if (indices.length === 0 || !scene) return current;
          return {
            clusterId,
            members: sceneMembers(scene, indices),
            anchor: position,
          };
        });
        return;
      }
      setSpiderfiedCluster(null);
      setViewState((state) => ({
        ...state,
        longitude: position[0],
        latitude: position[1],
        // The controller's ceiling, restated: an expansion zoom past the
        // deepest level the tile proxy serves would leave the bubble open over
        // a blank map.
        zoom: Math.min(GEO_MAX_ZOOM, zoom),
      }));
    },
    [clusterIndex, scene, setViewState],
  );

  // Any reframe collapses the fan: the spiral was built for one camera and a
  // moved map should return to bubbles rather than drag stale legs around.
  useEffect(() => {
    setSpiderfiedCluster(null);
  }, [clusterFrame, mapMode, scene]);

  // The fan stands on the drawn ground under its anchor, like every other
  // mark; at sea level a pitched street view projects it off the bottom of
  // the canvas. Re-grounded each time the ground settles, keeping its identity
  // when nothing moved so the layers below are not rebuilt.
  const groundedSpiderfyRef = useRef<GroundedSpiderfyGroup[] | null>(null);
  const groundedSpiderfiedGroups = useMemo(() => {
    void groundRevision;
    const map = mapRef.current;
    if (!map || !spiderfiedGroups) {
      groundedSpiderfyRef.current = null;
      return null;
    }
    const grounded = groundedSpiderfyGroups(
      spiderfiedGroups,
      terrainGround(map),
      trackElevationFallbackRef.current,
      groundedSpiderfyRef.current,
    );
    groundedSpiderfyRef.current = grounded;
    return grounded;
  }, [groundRevision, spiderfiedGroups]);

  const actionRingLayers = useGeoActionRings({
    scene,
    live,
    zoom: viewState.zoom,
    knownModelMatrix: knownElevationMatrix,
    unknownModelMatrix: trackModelMatrix,
    actionableEntityIds,
    drawsEntities,
    clustersVisible: clusterBubblesWanted(mapMode, clusteredNodeIndices.size),
    clusterSingletonIndices: drawnClusterFrame.singletonIndices,
    spiderfiedEntityIds,
    positionedEntityIds: tracks.positionedEntityIds,
    onSelectNode: drawingMode !== "draw" ? onSelectNodeProp : undefined,
  });
  const spiderfyLayers = useMemo(() => {
    if (!scene || !groundedSpiderfiedGroups) return null;
    const onProxySelect =
      onSelectNodeProp && drawingMode !== "draw"
        ? (pick: { entityId: string; contextRows?: string[] }) =>
            onSelectNode(pick.entityId, pick.contextRows)
        : undefined;
    return createSpiderfyLayers({
      groups: groundedSpiderfiedGroups,
      // The quantized label camera in both modes: keying on the raw zoom
      // rebuilt every proxy position on each fractional tick of a zoom
      // gesture, for a fan whose pixel geometry the quantization step
      // already tracks closely enough.
      zoom: labelZoom,
      theme,
      idSuffix: mapMode === "clusters" ? "cluster" : "points",
      // With the member's own mark suppressed under the fan, the proxy
      // carries the selection emphasis.
      selectedEntityId: selectedNodeId,
      actionableEntityIds: live ? actionableEntityIds : EMPTY_ENTITY_ID_SET,
      onSelectMember: onProxySelect,
    }) as unknown as Layer[];
  }, [
    drawingMode,
    actionableEntityIds,
    groundedSpiderfiedGroups,
    labelZoom,
    mapMode,
    live,
    onSelectNode,
    onSelectNodeProp,
    scene,
    selectedNodeId,
    theme,
  ]);

  const clusterLayers = useMemo(() => {
    // Bubbles are drawn in the pane-wide clusters mode AND in points mode
    // for the types that declare ``render_as: cluster``: those types' dots
    // are suppressed above (``filteredHiddenIds``) on the promise that a
    // bubble speaks for them, and without this branch the promise was
    // broken -- a hazard layer of thousands drew nothing at all.
    if (!scene || !clusterBubblesWanted(mapMode, clusteredNodeIndices.size)) {
      return null;
    }
    return createGeoClusterLayers({
      frame: {
        ...groundedClusterFrame,
        singletonIndices: groundedClusterFrame.singletonIndices.filter(
          (index) => !iconSuppressedIndices.has(index),
        ),
      },
      scene,
      theme,
      radiusScale: dotRadiusScale,
      // Same rule as the node layer: in draw mode a click is a corner of the
      // region being traced, not a drill-down.
      onExpandCluster: drawingMode === "draw" ? undefined : handleExpandCluster,
      onSelectNode:
        onSelectNodeProp && drawingMode !== "draw"
          ? (index) => onSelectNode(scene.getNodeId(index))
          : undefined,
    }) as unknown as Layer[];
  }, [
    clusteredNodeIndices,
    groundedClusterFrame,
    dotRadiusScale,
    drawingMode,
    handleExpandCluster,
    iconSuppressedIndices,
    mapMode,
    onSelectNode,
    onSelectNodeProp,
    scene,
    theme,
  ]);

  // The labels are their own memo because they are the one part of the scene
  // that depends on zoom. Left in the memo above, a scroll would rebuild the
  // node layer too, and deck.gl compares ``data`` by reference: an identical
  // wrapper still reads as a data change and re-uploads every node attribute.
  const labelLayers = useMemo(() => {
    if (visibleLabels.length === 0) return null;
    const built: Layer[] = [];
    for (const [known, modelMatrix, suffix] of [
      [true, knownElevationMatrix, "known"],
      [false, trackModelMatrix, "unknown"],
    ] as const) {
      const labels = visibleLabels.filter(
        (label) =>
          (scene?.nodeElevationKnown[label.nodeIndex] === 1) === known &&
          !tracks.positionedEntityIds.has(
            scene?.getNodeId(label.nodeIndex) ?? "",
          ),
      );
      if (labels.length === 0) continue;
      const labelLayer = createGeoLabelLayer(labels, theme, modelMatrix).clone({
        id: `${GEO_LABEL_LAYER_ID}-${suffix}`,
        // The baked offsets assume full-size dots; at continental zoom the
        // nameplate must hug the scaled disc rather than float 16px above it.
        getPixelOffset: (label: GeoLabelDatum) => [
          0,
          label.rank.radius * dotRadiusScale + LABEL_NODE_GAP_PX,
        ],
      }) as unknown as Layer;
      if (!emphasis) {
        built.push(labelLayer);
        continue;
      }
      const focused = labels.filter(
        (label) => (emphasis.focusNodes[label.nodeIndex] ?? 0) !== 0,
      );
      built.push(labelLayer.clone({ opacity: FOCUS_DIM_OPACITY }));
      if (focused.length > 0) {
        built.push(
          labelLayer.clone({
            id: `${GEO_LABEL_LAYER_ID}-${suffix}-focus`,
            data: focused,
          }),
        );
      }
    }
    return built;
  }, [
    dotRadiusScale,
    emphasis,
    knownElevationMatrix,
    scene,
    theme,
    trackModelMatrix,
    tracks.positionedEntityIds,
    visibleLabels,
  ]);

  const layers = useMemo(() => {
    return buildGeoLayerStack({
      graticuleLayer,
      imageryLayer,
      siteModelLayers: siteModels.layers,
      tiles3dLayer,
      extrudedZoneLayer,
      arcLayers,
      clusterLayers,
      alertLayers: alertLayers as unknown as Layer[] | null,
      trailLayers: trackFrame.trailLayers,
      courseOfActionLayers: courseOfActions.layers,
      showCourseOfActions: Boolean(showActionPlans || actionPreview),
      drawingLayers,
      nodeLayers,
      iconLayers,
      actionRingLayers,
      labelLayers,
      spiderfyLayers,
      movingMarkLayers: trackFrame.markLayers,
      annotationLayers,
      groundModelMatrix: trackModelMatrix,
    });
  }, [
    alertLayers,
    actionRingLayers,
    arcLayers,
    clusterLayers,
    courseOfActions.layers,
    extrudedZoneLayer,
    actionPreview,
    showActionPlans,
    drawingLayers,
    annotationLayers,
    graticuleLayer,
    imageryLayer,
    iconLayers,
    labelLayers,
    spiderfyLayers,
    nodeLayers,
    siteModels.layers,
    tiles3dLayer,
    trackFrame,
    trackModelMatrix,
  ]);

  // A click on open ground clears the selection, which is what puts the dimmed
  // scene back at full strength. Only once the drawing handlers have declined
  // the gesture, and never in draw mode, where empty ground is where the next
  // corner goes.
  const handleMapClick = useCallback(
    (info: GeoPointerInfo): boolean => {
      if (onAnnotationClick?.(info)) return true;
      if (drawingHandlers?.onClick(info)) return true;
      if (!onSelectNodeProp || drawingMode !== "pan") return false;
      // Deck found something: a dot, an icon, a bubble, a truck. That wins, and
      // the zone under it is not consulted at all -- a mark standing inside a
      // fence is still the thing the operator clicked.
      if (info.layer) return false;
      // Deck found nothing, so the click is either on a zone or on open
      // ground. Asking MapLibre is the ONLY way to tell: its fill is not a deck
      // pick target, which is what keeps a zone covering half the viewport from
      // swallowing the clearing click by default.
      const map = mapRef.current;
      const point = info.pixel;
      // In regions mode a click on a counted fill selects the entities the
      // fill stands for, found the same way a zone is: through MapLibre. On a
      // map keyed to an entity type, the region IS an entity, and the click
      // selects that one -- which is what opens its card and hands its id to
      // an embedding app.
      if (mapMode === "regions" && map && point && regions.counts) {
        const region = geoRegionAt(map, { x: point[0], y: point[1] });
        const keyedIndex = region
          ? regions.entityIndex?.get(region.id)
          : undefined;
        if (keyedIndex !== undefined && scene) {
          onSelectNode(scene.getNodeId(keyedIndex));
          return true;
        }
        const members = region
          ? regions.counts.members.get(region.id)
          : undefined;
        if (members && scene && onSelectRegionEntities) {
          onSelectRegionEntities(
            members.map((index) => scene.getNodeId(index)),
          );
          return true;
        }
      }
      const zone =
        map && point ? geoZoneAt(map, { x: point[0], y: point[1] }) : null;
      // A zone selects like any other entity. A miss clears, which is the
      // behaviour open ground has always had.
      onSelectNode(zone ? zone.entityId : null);
      return false;
    },
    [
      drawingHandlers,
      drawingMode,
      mapMode,
      onAnnotationClick,
      onSelectNode,
      onSelectNodeProp,
      onSelectRegionEntities,
      regions.counts,
      regions.entityIndex,
      scene,
    ],
  );

  // Every shape answers the pointer the way the extruded buildings do: a
  // hovered shape brightens and rings, and the selected one holds a stronger
  // ring. A drag never marks anything, because the map withholds hover while
  // it moves (see ``useGeoMapLibre``).
  useEffect(() => {
    const map = mapRef.current;
    const previous = markedZonesRef.current.selected;
    markedZonesRef.current.selected = selectedNodeId;
    if (map) markGeoZone(map, "selected", previous, selectedNodeId);
  }, [mapRef, selectedNodeId]);

  const cardHover = useGeoCardHover(scene, drawingHandlers?.onHover);
  const handleMapHover = useCallback(
    (info: GeoPointerInfo) => {
      const map = mapRef.current;
      const point = info.pixel;
      // A deck mark under the pointer wins, as it does for a click, and in
      // draw or edit mode the pointer is placing vertices, not pointing at
      // shapes.
      const zoneId =
        map && point && !info.layer && drawingMode === "pan"
          ? (geoZoneAt(map, { x: point[0], y: point[1] })?.entityId ?? null)
          : null;
      cardHover(info, zoneId);
      // The pointer says what a click would do: a hand over anything that
      // selects, the map's own grab hand elsewhere. Drawing and annotating
      // own the cursor while they are active.
      if (map && drawingMode === "pan" && annotationMode === "pan") {
        map.getCanvas().style.cursor = info.layer || zoneId ? "pointer" : "";
      }
      const previous = markedZonesRef.current.hover;
      if (zoneId === previous) return;
      markedZonesRef.current.hover = zoneId;
      if (map) markGeoZone(map, "hover", previous, zoneId);
    },
    [annotationMode, cardHover, drawingMode, mapRef],
  );

  const handleMapContextMenu = useCallback(
    (info: GeoPointerInfo, event: MouseEvent): boolean => {
      const target = geoContextTarget(info, scene);
      if (!target || !onMapContextMenu) return false;
      onMapContextMenu(target, { x: event.clientX, y: event.clientY });
      return true;
    },
    [onMapContextMenu, scene],
  );

  useGeoMapLibre({
    containerRef,
    mapRef,
    overlayRef,
    secondaryGestureState,
    webglAvailable: webglAvailable && mapMountStable && basemapReady,
    setWebglAvailable,
    onMapReady: () => setMapReadyToken((token) => token + 1),
    style: mapStyle,
    requestPrefix: mapRequestPrefixes,
    viewState,
    setViewState,
    size,
    layers,
    dragPan,
    doubleClickZoom,
    // The map's own default cursor is a grab hand it manages itself; only a
    // drawing mode overrides it.
    cursor: annotationMode !== "pan" ? "crosshair" : drawingCursor,
    onClick: handleMapClick,
    onHover: handleMapHover,
    onContextMenu: handleMapContextMenu,
    onRequestFailed,
    onScenePlane: setScenePlaneMetres,
    // Vertex dragging only. In pan mode a drag is the map's, and handing the
    // drawing handlers a gesture they would decline anyway would put a pick
    // behind every frame of a pan.
    dragHandlers,
  });

  useGeoTrackAnimation({
    overlayRef,
    layers,
    temporal,
    playing,
    frameLayersAt: trackFrameAt,
  });

  // Pitch and bearing are the operator's to set once they have an opinion; the
  // fit is what forms the opinion for them. Both write the same view state the
  // controller drives, so a dragged rotate and a slider read as one camera.
  const handlePitchChange = useCallback(
    (pitch: number) => {
      setViewState((state) => ({ ...state, pitch: clampPitch(pitch) }));
    },
    [setViewState],
  );

  const handleBearingChange = useCallback(
    (bearing: number) => {
      setViewState((state) => ({
        ...state,
        bearing: normalizeBearing(bearing),
      }));
    },
    [setViewState],
  );

  const legend = arcs ? geoEvidenceLegend(arcs, theme) : [];

  // One instance, placed in whichever surface the pane gave us -- the same
  // rule the mode control follows.
  const cameraControl = geographic ? (
    <GeoCameraControl
      pitch={viewState.pitch ?? 0}
      bearing={viewState.bearing ?? 0}
      onPitchChange={handlePitchChange}
      onBearingChange={handleBearingChange}
    />
  ) : null;

  // What the map key explains besides the colour channel, by mode.
  let aggregateKey: GeoAggregateKey | null = null;
  switch (mapMode) {
    case "clusters":
      aggregateKey = {
        kind: "clusters",
        clusteredCount: drawnClusterFrame.clusteredCount,
        singletonCount: drawnClusterFrame.singletonIndices.length,
      };
      break;
    case "heat":
      aggregateKey = { kind: "heat", pointCount: heatPointCount };
      break;
    case "regions":
      aggregateKey = {
        kind: "regions",
        counts: regions.counts,
        values: regions.values,
        // The operator asked for a property and the window carrying it has
        // not arrived (a coloured, filtered window is built on first request):
        // say so rather than showing counts that read as the answer.
        pendingValueLabel:
          colorSelection.kind === "property" && !regions.values
            ? colorSelection.key.replace(/_/g, " ")
            : null,
        loading: regions.loading,
        failed: regions.failed,
      };
      break;
    case "points":
      break;
  }

  // One instance, placed in whichever of the two surfaces the pane gave us.
  // Written twice under inverse guards it was two call sites to keep in step
  // for one control.
  const modeControl = geographic ? (
    <GeoMapModeControl
      value={mapMode}
      onChange={onMapModeChange}
      regions={
        onRegionLevelChange && onRegionCountsChange
          ? {
              level: regionLevel,
              onLevelChange: onRegionLevelChange,
              showCounts: regionCounts,
              onShowCountsChange: onRegionCountsChange,
            }
          : undefined
      }
    />
  ) : null;

  const pendingOverlay = geoPendingOverlay({
    graphNodeCount: graph?.nodeCount ?? null,
    loading,
    preparing,
  });

  return (
    <div
      className="relative h-full w-full overflow-hidden bg-background"
      data-testid="geographic-network-canvas"
    >
      {/*
        `h-full w-full`, NOT `absolute inset-0`. MapLibre's own stylesheet
        declares `.maplibregl-map { position: relative }` and it is imported
        after Tailwind's utilities, so at equal specificity -- both are a
        single class -- it wins and the container is never absolute. `inset-0`
        then contributes nothing to a normal-flow block and the div collapses
        to its content height of ZERO: no viewport, no tiles requested, and,
        because the deck overlay is mounted above MapLibre's canvas, no nodes
        either. A blank white map with no error anywhere.

        Sizing from the parent instead of from the inset sidesteps the cascade
        entirely -- the parent is `relative h-full w-full`, so this is the same
        box either way, minus the dependency on winning a specificity tie.
      */}
      <div ref={containerRef} className="h-full w-full" />

      {!webglAvailable ? (
        <NetworkWebglUnavailable
          onRetry={() => setWebglAvailable(isWebglAvailable())}
        />
      ) : null}

      {/* The map is never torn down to show a spinner: the Deck instance owns
       *  the camera, so unmounting it mid-load would send the operator back
       *  out to the whole planet. The spinner overlays it instead. */}
      {pendingOverlay.spinner ? (
        <div className="pointer-events-none absolute inset-0 z-10">
          <CenteredSpinner />
        </div>
      ) : null}
      <GeoEmptyNotices
        wrongSpace={wrongSpace}
        missing={pendingOverlay.missing}
        preparing={preparing}
        artifactRequest={artifactRequest}
        onRetryBuild={onRetryBuild}
        summary={summary}
        hasTypeFilter={entityTypes.length > 0}
        hasFocus={focusEntityIds.length > 0}
        onClearFocus={onClearFocus}
        hasTemporalPositions={tracks.positionedCount > 0}
        onDiagnose={() => setDiagnosticsOpen(true)}
      />

      <GeoPlacementDiagnostics
        open={diagnosticsOpen}
        projectId={projectId}
        temporalRequested={tracks.requested}
        temporalResolved={tracks.positionedCount}
        unpairedPoints={tracks.unpairedPoints}
        temporalReadError={tracks.readError}
        onClose={() => setDiagnosticsOpen(false)}
        onBindingChanged={() => setBindingRevision((revision) => revision + 1)}
      />

      {/* What stays on the canvas is what is either spatially anchored or too
       *  important to be one pane-activation away: the placement count, and
       *  the two conditions that explain what the operator is looking at. The
       *  detail behind them lives in the shared rail.
       *
       *  Under the pane's search field rather than beside it, and away from
       *  the bottom controls: those two are what the placement readout used to
       *  be clipped by and hidden behind. */}
      <div className="pointer-events-none absolute left-3 top-14 z-10 flex max-w-[min(18rem,70%)] flex-col items-start gap-1.5">
        {basemapUnavailable ? (
          <div className="pointer-events-auto rounded-md border border-border/60 bg-background/85 px-2 py-1 text-caption text-muted-foreground shadow-sm backdrop-blur">
            {basemapUnavailableMessage(
              basemapUnavailable,
              embedded ? null : basemapUnavailableDetail,
            )}
          </div>
        ) : null}
        {/* The style document arrived and this client REFUSED it, because it
         *  still carried a URL the proxy had not rewritten. Stated rather than
         *  silently falling back to the graticule: loading it would have drawn
         *  a perfectly good map while handing the analyst's viewport to a CDN,
         *  so the refusal is the safe outcome and the operator is told which
         *  URL caused it. */}
        {styleFault ? (
          <div
            className="pointer-events-auto rounded-md border border-border/60 bg-background/85 px-2 py-1 text-caption text-muted-foreground shadow-sm backdrop-blur"
            data-testid="geo-style-fault-notice"
          >
            {styleFault}
          </div>
        ) : null}
        {/* The ground is flat, and that is a missing source rather than flat
         *  country. Stated next to the basemap's own notice because they are
         *  separate deployment decisions: a project can have ground cover and
         *  no elevation, or the reverse. */}
        {geographic ? (
          <GeoTerrainNotice
            reason={
              embedded && terrainUnavailable === "not_configured"
                ? null
                : terrainUnavailable
            }
            detail={embedded ? null : terrainUnavailableDetail}
          />
        ) : null}
        <GeoTemporalReadErrorNotice message={tracks.readError} />
        {/* NOT SHOWN FOR ``not_configured``, which is the default state of an
         *  optional feature nobody asked for -- a customer's own photogrammetry
         *  or CAD model of their site. Reporting it permanently was written
         *  when this pane had no other source of buildings; it now sits beside
         *  a city of them, so it reads as "your 3D buildings are missing" while
         *  the operator is looking at 3D buildings. The static message tried to
         *  word around that ("the map still draws the basemap's own buildings")
         *  and could not, because the server's detail overrides it with a
         *  sentence naming an environment variable -- deployment instructions
         *  in an analyst's viewport, for a feature that is not broken.
         *
         *  The other two reasons stay. Both mean somebody DID configure a
         *  tileset and it is not arriving, which is a fault and is worth the
         *  space. */}
        {tiles3dUnavailable && tiles3dUnavailable !== "not_configured" ? (
          <div
            className="pointer-events-auto rounded-md border border-border/60 bg-background/85 px-2 py-1 text-caption text-muted-foreground shadow-sm backdrop-blur"
            data-testid="geo-tiles3d-notice"
          >
            {tiles3dUnavailableMessage(
              tiles3dUnavailable,
              tiles3dUnavailableDetail,
            )}
          </div>
        ) : null}
        {/* Some marks have no sampled ground elevation, so the pane is drawing
         *  every mark on deck's scene plane rather than on the terrain. Stated
         *  because the alternative readings are both wrong: an operator would
         *  otherwise take a flat map over hilly ground as the terrain being
         *  off, or -- worse -- not notice, and read heights off a map that is
         *  not showing them. The count is what makes it fixable. */}
        {/* Nothing has been sampled at all, on a map that IS drawing terrain.
         *  Its own sentence rather than a variant of the one below, because
         *  the fix is different: this is not a coverage gap to chase, it is a
         *  pass that has not run yet for this project. Silent when the map has
         *  no terrain -- flat marks over flat ground is not a discrepancy, and
         *  a notice about elevation on a map with no relief is noise.
         *
         *  NEITHER NOTICE PRESCRIBES AN ACTION ANY MORE. They used to, because
         *  elevation only arrived when somebody saved a binding or ran a
         *  backfill. The write path enqueues now and a worker fills, so both
         *  states are TRANSIENT, and telling an operator to go and do
         *  something would send them to do work that is already happening. On
         *  a large project the first geographic read after an edit
         *  deliberately serves the artifact it already has rather than holding
         *  the projection lock, so this one can appear for a single read and
         *  be gone on the next -- which is the other reason it must not read
         *  as permanent. */}
        {/* Zones that exist and are not on this map -- capped by the read, or
         *  answered as a shape this layer cannot draw. Undrawn and absent are
         *  identical on a map, and only this side has anywhere to say which:
         *  silence here reads as "there is no fence in this area". */}
        {zones.notice ? (
          <div
            className="pointer-events-auto rounded-md border border-border/60 bg-background/85 px-2 py-1 text-caption text-muted-foreground shadow-sm backdrop-blur"
            data-testid="geo-zone-notice"
          >
            {zones.notice}
          </div>
        ) : null}
        {/* An icon a type declared that could not be drawn. Stated rather than
         *  silently falling back to discs: the only way to get here is an icon
         *  name that does not exist, which is an operator's typo in a type
         *  definition, and a five-second fix nobody can guess at from a map
         *  that merely looks ordinary. */}
        {iconFault ? (
          <div
            className="pointer-events-auto rounded-md border border-border/60 bg-background/85 px-2 py-1 text-caption text-muted-foreground shadow-sm backdrop-blur"
            data-testid="geo-icon-fault-notice"
          >
            {iconFault}
          </div>
        ) : null}
        {/* A click that selected nothing, explained. Without this a building
         *  the pane cannot resolve is indistinguishable from a click that
         *  missed, and the operator has no way to tell a conversion gap from
         *  an ontology one. */}
        {tiles3dPickNotice ? (
          <div
            className="pointer-events-auto rounded-md border border-border/60 bg-background/85 px-2 py-1 text-caption text-muted-foreground shadow-sm backdrop-blur"
            data-testid="geo-tiles3d-pick-notice"
          >
            {tiles3dPickNotice}
          </div>
        ) : null}
        {/* Without a header to portal into, the mode switch and the camera
         *  stay on the canvas: a pane in a grid still has to be able to change
         *  what it is drawing and where it is looking from. One wrapper for
         *  both, because both are guarded by the same condition and are never
         *  independently present -- two would be two call sites to keep in
         *  step for one strip of chrome. */}
        {!headerToolsSlot && modeControl ? (
          <div className="pointer-events-auto flex items-center gap-2 rounded-md border border-border/60 bg-background/85 px-1 py-0.5 shadow-sm backdrop-blur">
            {modeControl}
            {imageryControl}
            {siteModelControl}
            {cameraControl}
          </div>
        ) : null}
      </div>

      {/* The credit a self-hosted 3D set declares for itself, shown for as
       *  long as its geometry is drawn. Null for the ordinary case of a model
       *  the deployment owns outright, which owes no credit at all -- and the
       *  BASEMAP's own mandatory credits are not here, they are on the map
       *  itself (see ``geoMapAttribution``).
       *
       *  Above the map's own attribution control rather than beside it: the
       *  two say different things about different layers, and stacking them
       *  keeps the licence line the one an eye lands on first. */}
      {tiles3dAttributionLine ? (
        <div
          className="pointer-events-none absolute bottom-5 right-2 z-10 rounded bg-background/70 px-1.5 py-0.5 text-[9px] text-muted-foreground backdrop-blur"
          data-testid="geo-tiles3d-attribution"
        >
          {tiles3dAttributionLine}
        </div>
      ) : null}

      {onMapStyleDialogOpenChange &&
      onBasemapStyleChange &&
      onPlaceLabelsChange &&
      onPlaceLabelSizeChange ? (
        <GeoMapStyleDialog
          open={mapStyleDialogOpen}
          onOpenChange={onMapStyleDialogOpenChange}
          projectId={projectId}
          theme={theme}
          basemapStyle={basemapStyle}
          onBasemapStyleChange={onBasemapStyleChange}
          placeLabels={placeLabels}
          onPlaceLabelsChange={onPlaceLabelsChange}
          placeLabelSize={placeLabelSize}
          onPlaceLabelSizeChange={onPlaceLabelSizeChange}
          overlayCatalogue={overlayCatalogue}
          activeOverlays={overlays}
          onOverlaysChange={onOverlaysChange ?? (() => undefined)}
          camera={viewState}
        />
      ) : null}
      {hoveredEdge ? <GeoEdgeHoverReadout edge={hoveredEdge} /> : null}
      {regions.hovered ? (
        <GeoHoverReadout
          x={regions.hovered.x}
          y={regions.hovered.y}
          title={regions.hovered.name}
          detail={
            regions.hovered.value === undefined
              ? i18nT("{value0} entities", {
                  value0: formatNumber(regions.hovered.count),
                })
              : regionValueText(regions.hovered.value)
          }
          testId="geo-region-readout"
        />
      ) : null}

      {geographic ? (
        <div className="pointer-events-none absolute bottom-3 right-3 top-3 z-20 max-w-[calc(100%-1.5rem)]">
          <GeoMapLegend
            trackEntries={tracks.legend}
            markEntries={geoAssetMarkLegend(tracks.marks, theme, {
              history: temporalAllTime,
              unkeyedNoValue: keyWithDatedPlaces.unkeyedNoValue,
            })}
            showAlerts={replayAlerts.alerts.length > 0}
            showActionRings={actionRingLayers.length > 0 || (live && Boolean(
              groundedSpiderfiedGroups?.some((group) =>
                group.members.slice(0, SPIDERFY_MAX_LEGS).some(
                  (member) => actionableEntityIds.has(member.entityId),
                ),
              ),
            ))}
            // Presence, not capability: a live pane with no plan drawn was
            // showing a "Planned recovery" row explaining a line that did not
            // exist. Every other row in this key already follows its data.
            showActionPlans={
              showActionPlans && courseOfActions.courses.length > 0
            }
            showAlternativeRoute={courseOfActions.courses.some(
              (course) => course.routeKind === "alternative",
            )}
            routeState={selectedRouteState}
            stateEntries={mapStateLegendEntries}
            colorLegend={keyWithDatedPlaces.legend}
            aggregate={aggregateKey}
            overlays={{ catalogue: overlayCatalogue, active: overlays, onActiveChange: onOverlaysChange }}
            compact={size.width < 640 || size.height < 400}
          />
        </div>
      ) : null}

      {/* The rail owns the map's explanatory chrome when the pane is active.
       *  With no rail the canvas keeps the badge only: an inactive pane in a
       *  four-up grid has no room for a legend, and one click makes it the
       *  active pane and brings the detail back. */}
      {chromeSlot && (summary || tracks.legend.length > 0)
        ? createPortal(
            <div className="flex flex-col gap-2">
              {summary ? (
                <GeoPlacementPanel
                  summary={summary}
                  temporalResolved={tracks.positionedCount}
                  temporalRequested={tracks.requested}
                  onDiagnose={() => setDiagnosticsOpen(true)}
                />
              ) : null}
              {/* What the map noticed but cannot draw. Mounted next to the
               *  placement panel because it is the same claim about a
               *  different population, and silent when everything alerting is
               *  on screen. */}
              <GeoOffMapAlertsPanel offMap={replayAlerts.off_map} />
              {/* Only while the map is actually coloured by state: a legend
               *  for a channel nothing is using is noise in a rail that is
               *  already competing for a quarter of a four-up cell. */}
              {colorSelection.kind === "object_state" ? (
                <GeoStateLegend
                  rows={objectStateResult.legend}
                  colors={objectStates?.colors ?? null}
                  statelessCount={objectStateResult.statelessCount}
                  loading={objectStateResult.loading}
                  failed={objectStateResult.failed}
                  overBudget={objectStateResult.overBudget}
                />
              ) : null}
              <GeoEvidenceLegend entries={legend} />
              <GeoTrackLegend entries={tracks.legend} />
            </div>,
            chromeSlot,
          )
        : null}

      {headerToolsSlot && geographic
        ? createPortal(
            <>
              {modeControl}
              {imageryControl}
              {siteModelControl}
              {cameraControl}
            </>,
            headerToolsSlot,
          )
        : null}
    </div>
  );
}
