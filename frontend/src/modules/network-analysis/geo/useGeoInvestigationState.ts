import { mapTheme } from "./geoCartography";
import type { MapViewState } from "@deck.gl/core";
import { useCallback, useRef, useState } from "react";
import type { DrawnPolygon } from "./drawing/types";
import type { GeoTypeRenderMode } from "./useGeoEntityIcons";
import { parseGeoMapMode, type GeoMapMode } from "./geoMapMode";
import { parseGeoRegionLevel, type GeoRegionLevel } from "./geoRegions";
import { isBasemapStyleName } from "./geoBasemap";
import {
  DEFAULT_PLACE_LABEL_STYLE,
  parseGeoPlaceLabelSize,
  parseGeoPlaceLabels,
  type GeoPlaceLabelSize,
  type GeoPlaceLabels,
} from "./geoMapStyle";
import type { GeoAnnotation } from "./annotations/types";
import {
  parseGeoSpaceTimeSearchRef,
  type GeoSpaceTimeSearchRef,
} from "./geoSpaceTimeSearchRef";

/** A non-empty entity type name keys the regions; anything else is the count map. */
/** ``{ news_item: "cluster", country: "point" }`` from a pane command.
 *
 *  Both directions are expressible on purpose: a layer the ontology declares
 *  as clustered has to be forceable back to points for one look, or the
 *  override is only half a control. Entries that are not a known mode are
 *  dropped rather than guessed, and an empty object clears every override
 *  back to what each type declares.
 */
function parseGeoRenderModes(
  value: unknown,
): ReadonlyMap<string, GeoTypeRenderMode> | null {
  if (typeof value !== "object" || value === null || Array.isArray(value)) {
    return null;
  }
  const modes = new Map<string, GeoTypeRenderMode>();
  for (const [type, mode] of Object.entries(value as Record<string, unknown>)) {
    if (!type) continue;
    if (mode === "cluster" || mode === "point") modes.set(type, mode);
  }
  return modes;
}

function parseRegionEntityType(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

/** The overlay ids switched on, in order, or null when the value is not a
 *  list. Unknown ids are kept: the catalogue decides what draws, and an id
 *  this deployment does not offer is simply never drawn. */
export function parseGeoOverlays(value: unknown): string[] | null {
  if (!Array.isArray(value)) return null;
  const ids: string[] = [];
  for (const entry of value) {
    if (typeof entry !== "string") continue;
    const id = entry.trim().toLowerCase();
    if (id && !ids.includes(id)) ids.push(id);
  }
  return ids;
}

function initialMapMode(value: unknown): GeoMapMode {
  return parseGeoMapMode(value) ?? "points";
}

/** A chosen ground style by name, or null to follow the app theme. */
function initialBasemapStyle(value: unknown): string | null {
  return typeof value === "string" && (mapTheme(value) || isBasemapStyleName(value)) ? value : null;
}

export function useGeoInvestigationState(
  initialState: Record<string, unknown> | null | undefined,
) {
  const [camera, setCamera] = useState<Partial<MapViewState> | null>(() =>
    initialState?.geo_camera && typeof initialState.geo_camera === "object"
      ? (initialState.geo_camera as Partial<MapViewState>)
      : null,
  );
  const [cameraRestore, setCameraRestore] = useState<Partial<MapViewState> | null>(camera);
  // Collapsed unless a saved workspace or command explicitly opened it: the
  // scrubber is a tool you reach for, not chrome every map pays for.
  const [timelineCollapsed, setTimelineCollapsed] = useState(
    initialState?.geo_timeline_collapsed !== false,
  );
  const [zones, setZones] = useState<DrawnPolygon[]>(() =>
    Array.isArray(initialState?.drawn_zones)
      ? (initialState.drawn_zones as DrawnPolygon[])
      : [],
  );
  const [annotations, setAnnotations] = useState<GeoAnnotation[]>(() =>
    Array.isArray(initialState?.geo_annotations)
      ? (initialState.geo_annotations as GeoAnnotation[])
      : [],
  );
  const zonesRef = useRef(zones);
  const annotationsRef = useRef(annotations);
  const undoRef = useRef<Array<{ zones: DrawnPolygon[]; annotations: GeoAnnotation[] }>>([]);
  const redoRef = useRef<Array<{ zones: DrawnPolygon[]; annotations: GeoAnnotation[] }>>([]);
  const [historyCounts, setHistoryCounts] = useState({ undo: 0, redo: 0 });

  const commitMarkup = useCallback((nextZones: DrawnPolygon[], nextAnnotations: GeoAnnotation[]) => {
    if (nextZones === zonesRef.current && nextAnnotations === annotationsRef.current) return;
    undoRef.current = [
      ...undoRef.current.slice(-99),
      { zones: zonesRef.current, annotations: annotationsRef.current },
    ];
    redoRef.current = [];
    zonesRef.current = nextZones;
    annotationsRef.current = nextAnnotations;
    setZones(nextZones);
    setAnnotations(nextAnnotations);
    setHistoryCounts({ undo: undoRef.current.length, redo: 0 });
  }, []);

  const updateZones = useCallback((next: DrawnPolygon[]) => {
    commitMarkup(next, annotationsRef.current);
  }, [commitMarkup]);

  const updateAnnotations = useCallback((next: GeoAnnotation[]) => {
    commitMarkup(zonesRef.current, next);
  }, [commitMarkup]);

  const restoreMarkupSnapshot = useCallback(
    (snapshot: { zones: DrawnPolygon[]; annotations: GeoAnnotation[] }) => {
      zonesRef.current = snapshot.zones;
      annotationsRef.current = snapshot.annotations;
      setZones(snapshot.zones);
      setAnnotations(snapshot.annotations);
      setHistoryCounts({ undo: undoRef.current.length, redo: redoRef.current.length });
    },
    [],
  );

  const undoMarkup = useCallback(() => {
    const previous = undoRef.current.at(-1);
    if (!previous) return;
    undoRef.current = undoRef.current.slice(0, -1);
    redoRef.current = [
      ...redoRef.current.slice(-99),
      { zones: zonesRef.current, annotations: annotationsRef.current },
    ];
    restoreMarkupSnapshot(previous);
  }, [restoreMarkupSnapshot]);

  const redoMarkup = useCallback(() => {
    const next = redoRef.current.at(-1);
    if (!next) return;
    redoRef.current = redoRef.current.slice(0, -1);
    undoRef.current = [
      ...undoRef.current.slice(-99),
      { zones: zonesRef.current, annotations: annotationsRef.current },
    ];
    restoreMarkupSnapshot(next);
  }, [restoreMarkupSnapshot]);
  const [renderModes, setRenderModes] = useState<
    ReadonlyMap<string, GeoTypeRenderMode>
  >(() => parseGeoRenderModes(initialState?.geo_render_modes) ?? new Map());
  const [mapMode, setMapMode] = useState<GeoMapMode>(() =>
    initialMapMode(initialState?.geo_map_mode),
  );
  // Which boundaries the regions mode fills: countries, states, or whichever
  // the zoom calls for.
  const [regionLevel, setRegionLevel] = useState<GeoRegionLevel>(
    () => parseGeoRegionLevel(initialState?.geo_region_level) ?? "auto",
  );
  // Key each region to the entity of one type standing for it, so the fills
  // read that entity's colour property and a click selects it. Null is the
  // plain count map.
  const [regionEntityType, setRegionEntityType] = useState<string | null>(() =>
    parseRegionEntityType(initialState?.geo_region_entity_type),
  );
  // The numbers on the fills. On by default: the count is the reading.
  const [regionCounts, setRegionCounts] = useState(
    initialState?.geo_region_counts !== false,
  );
  const [showLabels, setShowLabels] = useState(
    initialState?.geo_show_labels === true,
  );
  const [showRelationships, setShowRelationships] = useState(
    initialState?.geo_show_relationships === true,
  );
  // Movement trails between a person's dated places. Off by default: a map
  // of where people ARE is not a map of every move they ever made, and the
  // trails are straight lines between places, not routes anyone travelled.
  const [showTrails, setShowTrails] = useState(
    initialState?.geo_show_trails === true,
  );
  const [showImagery, setShowImagery] = useState(
    initialState?.geo_show_imagery === true,
  );
  // The ground cartography and how its place names are drawn. Null style means
  // the theme's default; the pane never persists a name it did not choose.
  const [basemapStyle, setBasemapStyle] = useState<string | null>(() =>
    initialBasemapStyle(initialState?.geo_basemap_style),
  );
  const [placeLabels, setPlaceLabels] = useState<GeoPlaceLabels>(
    () => parseGeoPlaceLabels(initialState?.geo_place_labels) ?? DEFAULT_PLACE_LABEL_STYLE.labels,
  );
  // Raster overlays on the ground (radar and the like), by catalogue id.
  const [overlays, setOverlays] = useState<string[]>(
    () => parseGeoOverlays(initialState?.geo_overlays) ?? [],
  );
  const [placeLabelSize, setPlaceLabelSize] = useState<GeoPlaceLabelSize>(
    () =>
      parseGeoPlaceLabelSize(initialState?.geo_place_label_size) ??
      DEFAULT_PLACE_LABEL_STYLE.size,
  );
  // Start with the complete recorded history; preserve an explicit saved time selection.
  const [allTime, setAllTime] = useState(initialState?.geo_all_time !== false);
  const [spaceTimeSearch, setSpaceTimeSearch] = useState<GeoSpaceTimeSearchRef | null>(() =>
    parseGeoSpaceTimeSearchRef(initialState?.geo_space_time_search),
  );

  const restore = useCallback((command: Record<string, unknown>) => {
    undoRef.current = [];
    redoRef.current = [];
    setHistoryCounts({ undo: 0, redo: 0 });
    if (command.geo_camera && typeof command.geo_camera === "object") {
      const nextCamera = command.geo_camera as Partial<MapViewState>;
      setCamera(nextCamera);
      setCameraRestore({ ...nextCamera });
    }
    if (Array.isArray(command.drawn_zones)) {
      const next = command.drawn_zones as DrawnPolygon[];
      zonesRef.current = next;
      setZones(next);
    }
    if (Array.isArray(command.geo_annotations)) {
      const next = command.geo_annotations as GeoAnnotation[];
      annotationsRef.current = next;
      setAnnotations(next);
    }
    if (typeof command.geo_timeline_collapsed === "boolean") {
      setTimelineCollapsed(command.geo_timeline_collapsed);
    }
    const mode = parseGeoMapMode(command.geo_map_mode);
    if (mode) setMapMode(mode);
    const renderModeOverrides = parseGeoRenderModes(command.geo_render_modes);
    if (renderModeOverrides) setRenderModes(renderModeOverrides);
    const level = parseGeoRegionLevel(command.geo_region_level);
    if (level) setRegionLevel(level);
    if ("geo_region_entity_type" in command) {
      setRegionEntityType(parseRegionEntityType(command.geo_region_entity_type));
    }
    if (typeof command.geo_region_counts === "boolean") {
      setRegionCounts(command.geo_region_counts);
    }
    if (typeof command.geo_show_labels === "boolean") {
      setShowLabels(command.geo_show_labels);
    }
    if (typeof command.geo_show_relationships === "boolean") {
      setShowRelationships(command.geo_show_relationships);
    }
    if (typeof command.geo_show_trails === "boolean") {
      setShowTrails(command.geo_show_trails);
    }
    if (typeof command.geo_show_imagery === "boolean") {
      setShowImagery(command.geo_show_imagery);
    }
    if ("geo_basemap_style" in command) {
      setBasemapStyle(initialBasemapStyle(command.geo_basemap_style));
    }
    const labels = parseGeoPlaceLabels(command.geo_place_labels);
    if (labels) setPlaceLabels(labels);
    const nextOverlays = parseGeoOverlays(command.geo_overlays);
    if (nextOverlays) setOverlays(nextOverlays);
    const labelSize = parseGeoPlaceLabelSize(command.geo_place_label_size);
    if (labelSize) setPlaceLabelSize(labelSize);
    if (typeof command.geo_all_time === "boolean") {
      setAllTime(command.geo_all_time);
    }
    if ("geo_space_time_search" in command) {
      setSpaceTimeSearch(parseGeoSpaceTimeSearchRef(command.geo_space_time_search));
    }
  }, []);

  return {
    camera,
    setCamera,
    cameraRestore,
    timelineCollapsed,
    setTimelineCollapsed,
    zones,
    setZones: updateZones,
    annotations,
    setAnnotations: updateAnnotations,
    canUndoMarkup: historyCounts.undo > 0,
    canRedoMarkup: historyCounts.redo > 0,
    undoMarkup,
    redoMarkup,
    mapMode,
    renderModes,
    setMapMode,
    regionLevel,
    setRegionLevel,
    regionEntityType,
    setRegionEntityType,
    regionCounts,
    setRegionCounts,
    showLabels,
    setShowLabels,
    showRelationships,
    setShowRelationships,
    showTrails,
    setShowTrails,
    showImagery,
    setShowImagery,
    basemapStyle,
    setBasemapStyle,
    placeLabels,
    setPlaceLabels,
    overlays,
    setOverlays,
    placeLabelSize,
    setPlaceLabelSize,
    allTime,
    setAllTime,
    spaceTimeSearch,
    setSpaceTimeSearch,
    restore,
    persisted: {
      geo_camera: camera,
      drawn_zones: zones,
      geo_annotations: annotations,
      geo_timeline_collapsed: timelineCollapsed,
      geo_map_mode: mapMode,
      geo_render_modes: Object.fromEntries(renderModes),
      geo_region_level: regionLevel,
      geo_region_entity_type: regionEntityType,
      geo_region_counts: regionCounts,
      geo_show_labels: showLabels,
      geo_show_relationships: showRelationships,
      geo_show_trails: showTrails,
      geo_all_time: allTime,
      geo_show_imagery: showImagery,
      geo_basemap_style: basemapStyle,
      geo_place_labels: placeLabels,
      geo_overlays: overlays,
      geo_place_label_size: placeLabelSize,
      geo_space_time_search: spaceTimeSearch,
    },
  };
}
