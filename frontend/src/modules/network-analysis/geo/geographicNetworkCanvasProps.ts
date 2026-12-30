import type { RecordedTimeDomain } from "./geoRecordedTime";
import type { PackedNetworkBinaryGraph } from "../network-binary-format";
import type { ColorLegendModel } from "../colorLegendModel";
import type { ColorSelection, SizeMetric } from "../types";
import type { GraphArtifactRequestMeta } from "../graph-types";
import type { GeoDrawing } from "./drawing/useGeoDrawing";
import type { GeoViewportBounds } from "./geoCoordinates";
import type { GeoMapMode } from "./geoMapMode";
import type { GeoRegionLevel } from "./geoRegions";
import type { GeoPlaceLabelSize, GeoPlaceLabels } from "./geoMapStyle";
import type { GeoTemporalSelection } from "./geoTemporal";
import type { UseGeoAlertsResult } from "./useGeoAlerts";
import type { MapViewState } from "@deck.gl/core";
import type { Layer } from "@deck.gl/core";
import type { GeoAnnotationMode } from "./annotations/types";
import type { GeoPointerInfo } from "./drawing/types";
import type { GeoDrawingHandlers } from "./drawing/useGeoDrawing";
import type { GeoImageryFrame } from "./geoImageryLayer";
import type { GeoContextTarget } from "./geoContextTarget";
import type { EntityDetail } from "../entity-types";
import type { GeoTypePresentation, GeoTypeRenderMode } from "./useGeoEntityIcons";
import type { GeoActionSimulation } from "./geoActionSimulation";

/** Inputs owned by the pane and consumed by the geographic renderer. */
export interface GeographicNetworkCanvasProps {
  typePresentation?: GeoTypePresentation;
  projectId: string;
  /** A ``lnglat`` artifact. Projection-space coordinates are never drawn as
   *  longitude/latitude. */
  graph: PackedNetworkBinaryGraph | null;
  loading?: boolean;
  /** True while the server is building the artifact for this viewport. The
   *  pane has nothing to draw yet, which is a different answer from a project
   *  with no map. */
  preparing?: boolean;
  /** The queued build behind ``preparing``, when the server named it. */
  artifactRequest?: GraphArtifactRequestMeta | null;
  /** Requeue a failed build by request id; a reload alone never does. */
  onRetryBuild?: (requestId: string) => Promise<void>;
  /** True while a window for a different viewport is in flight. */
  windowPending?: boolean;
  selectedNodeId?: string | null;
  selectedEntity?: EntityDetail | null;
  highlightedNodeIds?: readonly string[];
  hiddenIds?: ReadonlySet<string>;
  actionableEntityIds?: ReadonlySet<string>;
  actionTargetEntityIds?: ReadonlyMap<string, string>;
  actionPreview?: GeoActionSimulation | null;
  spotlightKeys?: ReadonlySet<string>;
  minMentionCount?: number;
  entityTypes?: readonly string[];
  /** Per-layer rendering the operator changed for this session only.
   *
   *  The ontology's ``geo_binding.render_as`` is the declared default; this
   *  overrides it for named types while the pane is open and is deliberately
   *  not persisted, so the declaration stays the single durable answer. A type
   *  absent here renders as its binding says. */
  clusteredTypeOverrides?: ReadonlyMap<string, GeoTypeRenderMode>;
  /** Centre entities restricting the window to their neighbourhood. Paired
   *  with a type filter these can select disjoint sets, which empties the map
   *  at every zoom level; the pane says so rather than blaming the camera. */
  focusEntityIds?: readonly string[];
  /** Drop those centres. Without it an impossible selection has no way out
   *  from the canvas itself. */
  onClearFocus?: () => void;
  relationshipTypes?: readonly string[];
  sizeMetric?: SizeMetric;
  colorSelection?: ColorSelection;
  /** The key for the active colour channel, derived by the pane from the
   *  same model the colour panel shows, so the map's legend and the map's
   *  colours can never disagree. Null while state colouring owns the key. */
  colorLegend?: { label: string; model: ColorLegendModel } | null;
  /** All-time replay: the scene answers for every instant at once and
   *  valid-time filtering is off. The scrubber still drives the replay
   *  sidecars (tracks, alerts, states). */
  temporalAllTime?: boolean;
  onRecordedTimeDomain?: (domain: RecordedTimeDomain | null) => void;
  drawing?: GeoDrawing;
  annotationLayers?: Layer[];
  annotationMode?: GeoAnnotationMode;
  imageryFrames?: readonly GeoImageryFrame[];
  showImagery?: boolean;
  onShowImageryChange?: (show: boolean) => void;
  onAnnotationClick?: (info: GeoPointerInfo) => boolean;
  annotationDragHandlers?: GeoDrawingHandlers;
  annotationDragging?: boolean;
  fitToken?: number;
  focusLocation?: {
    longitude: number;
    latitude: number;
    token: number;
    zoom?: number;
    pitch?: number;
    bearing?: number;
  } | null;
  chromeSlot?: HTMLElement | null;
  headerToolsSlot?: HTMLElement | null;
  showLabels: boolean;
  showRelationships: boolean;
  /** Movement trails between a person's dated places. Off by default. */
  showTrails?: boolean;
  /** A ground style chosen for this pane, or null for the theme's default. */
  basemapStyle?: string | null;
  /** Raster overlays switched on, by catalogue id (``geo_overlays``). */
  overlays?: string[];
  onOverlaysChange?: (ids: string[]) => void;
  placeLabels?: GeoPlaceLabels;
  placeLabelSize?: GeoPlaceLabelSize;
  /** The map style dialog lives on the canvas: it renders each theme at the
   *  camera the canvas is looking through. */
  onBasemapStyleChange?: (style: string | null) => void;
  onPlaceLabelsChange?: (labels: GeoPlaceLabels) => void;
  onPlaceLabelSizeChange?: (size: GeoPlaceLabelSize) => void;
  mapStyleDialogOpen?: boolean;
  onMapStyleDialogOpenChange?: (open: boolean) => void;
  mapMode: GeoMapMode;
  /** Regions mode: which boundaries to fill, and the control to change it. */
  regionLevel?: GeoRegionLevel;
  /** Key each region to the entity of this type standing for it; the fills
   *  colour by that entity's colour property and a click selects it. Null
   *  is the count map. */
  regionEntityType?: string | null;
  onRegionLevelChange?: (level: GeoRegionLevel) => void;
  regionCounts?: boolean;
  onRegionCountsChange?: (show: boolean) => void;
  /** A clicked region hands its entities to the pane as a group selection. */
  onSelectRegionEntities?: (entityIds: string[]) => void;
  onMapModeChange: (mode: GeoMapMode) => void;
  /** ``contextRows`` is what the clicked mark asserts (a place's dates);
   *  absent for a plain node click. */
  onSelectNode?: (entityId: string | null, contextRows?: string[]) => void;
  onMapContextMenu?: (
    target: GeoContextTarget,
    position: { x: number; y: number },
  ) => void;
  /** Shown inside an app: its readers cannot act on deployment settings. */
  embedded?: boolean;
  onViewportChange?: (bounds: GeoViewportBounds, zoom: number) => void;
  /** Windowed incidents shared with the replay lane. */
  alertResult: UseGeoAlertsResult;
  /** Visible query window and playhead for trajectory reads and layers. */
  temporal: GeoTemporalSelection;
  /** True while the visual playhead should interpolate between semantic ticks. */
  playing: boolean;
  /** Live mode coalesces moving-window invalidations instead of restarting the
   *  historical read whenever the window advances. */
  live: boolean;
  liveRevision: number;
  initialCamera?: Partial<MapViewState> | null;
  onCameraChange?: (camera: MapViewState) => void;
  /** Planned operation routes are live decision aids, never historical facts. */
  showActionPlans?: boolean;
}
