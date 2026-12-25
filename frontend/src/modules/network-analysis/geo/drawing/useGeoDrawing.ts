/**
 * The drawing interaction, as one hook the geographic pane spreads onto Deck.
 *
 * Every state transition that touches a persisted zone goes through the pure
 * functions in ``zones.ts``; this hook owns only the ephemeral parts (the
 * draft vertex list, the cursor, the in-flight drag) and the mapping from
 * deck.gl pointer callbacks onto those transitions.
 *
 * The pane stays the owner of the zone list (``zones`` / ``onZonesChange``)
 * because the zones are persisted in the pane's snapshot, and a hook holding
 * its own copy would fork the moment a snapshot restore lands.
 */

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { Layer } from "@deck.gl/core";
import {
  buildDrawingLayers,
  DRAFT_VERTICES_LAYER_ID,
  DRAWN_ZONE_OUTLINES_LAYER_ID,
  DRAWN_ZONES_LAYER_ID,
  VERTEX_HANDLE_LAYER_ID,
} from "./layers";
import { isLngLatInRange } from "../geoCoordinates";
import { closeRing, openRing, validateRing } from "./ring";
import {
  commitDraft,
  deleteZone as deleteZoneAt,
  deleteZoneVertex,
  moveZoneVertex,
  renameZone as renameZoneAt,
  setZoneTone as setZoneToneAt,
  toggleZoneFilter,
  zoneContainingPoint,
  MAX_DRAWN_ZONES,
} from "./zones";
import type {
  DrawingMode,
  DrawnPolygon,
  GeoPointerInfo,
  GeoRegionTone,
  LngLat,
  VertexRef,
} from "./types";
import type { LocalizedText } from "@/lib/i18n";
import { defineSourceText } from "@/lib/i18n";


export interface UseGeoDrawingParams {
  zones: DrawnPolygon[];
  onZonesChange: (zones: DrawnPolygon[]) => void;
  /** Fires with the newly closed region, so the pane can run region select. */
  onZoneCommitted?: (zone: DrawnPolygon) => void;
  /** Keeps map-object selection singular across regions and annotations. */
  onZoneSelected?: (zone: DrawnPolygon) => void;
  /** Disables every gesture, for a pane that is loading or read-only. */
  disabled?: boolean;
}

interface DragState {
  ref: VertexRef;
  position: LngLat;
}

export interface GeoDrawingHandlers {
  onClick: (info: GeoPointerInfo) => boolean;
  onHover: (info: GeoPointerInfo) => void;
  onDragStart: (info: GeoPointerInfo) => boolean;
  onDrag: (info: GeoPointerInfo) => boolean;
  onDragEnd: (info: GeoPointerInfo) => boolean;
}

export interface GeoDrawing {
  mode: DrawingMode;
  setMode: (mode: DrawingMode) => void;
  layers: Layer[];
  handlers: GeoDrawingHandlers;
  /** Spread onto Deck's ``controller`` so drawing does not fight the camera. */
  controllerOverrides: { dragPan: boolean; doubleClickZoom: boolean };
  cursorStyle: "crosshair" | "grabbing" | "pointer" | null;
  draft: LngLat[];
  draftInvalid: boolean;
  editingZoneId: string | null;
  setEditingZoneId: (id: string | null) => void;
  selectedVertex: VertexRef | null;
  error: LocalizedText | null;
  clearError: () => void;
  canDraw: boolean;
  commitCurrentDraft: () => void;
  cancelDraft: () => void;
  undoLastVertex: () => void;
  deleteZone: (id: string) => void;
  renameZone: (id: string, name: string) => void;
  toggleZone: (id: string) => void;
  setZoneTone: (id: string, tone: GeoRegionTone) => void;
}

function pickCoordinate(info: GeoPointerInfo): LngLat | null {
  const coordinate = info.coordinate;
  if (!coordinate || coordinate.length < 2) return null;
  const [lon, lat] = coordinate;
  if (!isLngLatInRange(lon, lat)) return null;
  return [lon, lat];
}

function vertexFromPick(info: GeoPointerInfo): VertexRef | null {
  if (info.layer?.id !== VERTEX_HANDLE_LAYER_ID) return null;
  const object = info.object as Partial<VertexRef> | undefined;
  if (!object || typeof object.polygonId !== "string") return null;
  if (typeof object.index !== "number") return null;
  return { polygonId: object.polygonId, index: object.index };
}

export function drawnZoneFromPick(info: GeoPointerInfo): DrawnPolygon | null {
  const layerId = info.layer?.id;
  if (
    layerId !== DRAWN_ZONE_OUTLINES_LAYER_ID &&
    layerId !== `${DRAWN_ZONES_LAYER_ID}-labels`
  )
    return null;
  const object = info.object as Partial<DrawnPolygon> | undefined;
  return object?.id && object.geometry?.type === "Polygon"
    ? (object as DrawnPolygon)
    : null;
}

export function useGeoDrawing(params: UseGeoDrawingParams): GeoDrawing {
  const {
    zones,
    onZonesChange,
    onZoneCommitted,
    onZoneSelected,
    disabled = false,
  } = params;
  const [mode, setModeState] = useState<DrawingMode>("pan");
  const [draft, setDraft] = useState<LngLat[]>([]);
  const [cursor, setCursor] = useState<LngLat | null>(null);
  const [editingZoneId, setEditingZoneId] = useState<string | null>(null);
  const [selectedVertex, setSelectedVertex] = useState<VertexRef | null>(null);
  const [drag, setDrag] = useState<DragState | null>(null);
  const [error, setError] = useState<LocalizedText | null>(null);

  // Latest-value refs for the pointer and keyboard handlers. Every reader runs
  // from a user event, which is always after the commit that synced them, so
  // syncing in an effect rather than during render loses nothing and keeps the
  // handlers referentially stable across a re-render mid-gesture.
  const zonesRef = useRef(zones);
  const draftRef = useRef(draft);
  const modeRef = useRef(mode);
  const selectedVertexRef = useRef(selectedVertex);
  const dragRef = useRef(drag);
  useEffect(() => {
    zonesRef.current = zones;
    draftRef.current = draft;
    modeRef.current = mode;
    selectedVertexRef.current = selectedVertex;
    dragRef.current = drag;
  }, [draft, drag, mode, selectedVertex, zones]);

  const applyMutation = useCallback(
    (mutation: {
      zones: DrawnPolygon[];
      error: LocalizedText | null;
    }): boolean => {
      if (mutation.error) {
        setError(mutation.error);
        return false;
      }
      setError(null);
      onZonesChange(mutation.zones);
      return true;
    },
    [onZonesChange],
  );

  const cancelDraft = useCallback(() => {
    setDraft([]);
    setError(null);
  }, []);

  const setMode = useCallback((next: DrawingMode) => {
    setModeState(next);
    // A draft that survived a mode switch would reappear on the next return
    // to draw mode with no visible cause.
    setDraft([]);
    setDrag(null);
    setError(null);
    if (next !== "edit") {
      setSelectedVertex(null);
      setEditingZoneId(null);
    }
  }, []);

  const commitCurrentDraft = useCallback(() => {
    const current = draftRef.current;
    if (current.length < 3) {
      setError(defineSourceText("A region needs at least three corners."));
      return;
    }
    const before = zonesRef.current;
    const mutation = commitDraft(before, current);
    if (!applyMutation(mutation)) return;
    setDraft([]);
    const committed = mutation.zones[mutation.zones.length - 1];
    if (committed) {
      setModeState("edit");
      setEditingZoneId(committed.id);
      onZoneCommitted?.(committed);
    }
  }, [applyMutation, onZoneCommitted]);

  const undoLastVertex = useCallback(() => {
    setDraft((current) => current.slice(0, -1));
    setError(null);
  }, []);

  const deleteZone = useCallback(
    (id: string) => {
      applyMutation(deleteZoneAt(zonesRef.current, id));
      setEditingZoneId((current) => (current === id ? null : current));
      setSelectedVertex((current) =>
        current?.polygonId === id ? null : current,
      );
    },
    [applyMutation],
  );

  const renameZone = useCallback(
    (id: string, name: string) => {
      applyMutation(renameZoneAt(zonesRef.current, id, name));
    },
    [applyMutation],
  );

  const toggleZone = useCallback(
    (id: string) => {
      applyMutation(toggleZoneFilter(zonesRef.current, id));
    },
    [applyMutation],
  );

  const setZoneTone = useCallback(
    (id: string, tone: GeoRegionTone) => {
      applyMutation(setZoneToneAt(zonesRef.current, id, tone));
    },
    [applyMutation],
  );

  // ---------------------------------------------------------------------
  // Pointer handlers. Each returns true when it consumed the gesture, which
  // is what deck.gl uses to stop the event reaching the graph layers.

  const onClick = useCallback(
    (info: GeoPointerInfo): boolean => {
      if (disabled) return false;
      if (modeRef.current === "draw") {
        // Clicking the first draft vertex closes the ring: the gesture every
        // map editor uses, and the only one that works on a touchpad where a
        // double click is easy to fumble.
        const object = info.object as { index?: number } | undefined;
        if (
          info.layer?.id === DRAFT_VERTICES_LAYER_ID &&
          object?.index === 0 &&
          draftRef.current.length >= 3
        ) {
          commitCurrentDraft();
          return true;
        }
        const coordinate = pickCoordinate(info);
        if (!coordinate) return false;
        setDraft((current) => [...current, coordinate]);
        setError(null);
        return true;
      }
      if (modeRef.current === "edit") {
        const vertex = vertexFromPick(info);
        if (vertex) {
          setSelectedVertex(vertex);
          return true;
        }
        const zone = drawnZoneFromPick(info);
        if (zone) {
          setEditingZoneId(zone.id);
          setSelectedVertex(null);
          onZoneSelected?.(zone);
          return true;
        }
      }
      const ground = !info.layer ? pickCoordinate(info) : null;
      const zone =
        drawnZoneFromPick(info) ??
        (ground ? zoneContainingPoint(zonesRef.current, ground) : null);
      if (zone) {
        setModeState("edit");
        setEditingZoneId(zone.id);
        setSelectedVertex(null);
        onZoneSelected?.(zone);
        return true;
      }
      return false;
    },
    [commitCurrentDraft, disabled, onZoneSelected],
  );

  const onHover = useCallback(
    (info: GeoPointerInfo) => {
      if (disabled || modeRef.current !== "draw") {
        setCursor(null);
        return;
      }
      setCursor(pickCoordinate(info));
    },
    [disabled],
  );

  const onDragStart = useCallback(
    (info: GeoPointerInfo): boolean => {
      if (disabled || modeRef.current !== "edit") return false;
      const vertex = vertexFromPick(info);
      if (!vertex) return false;
      const coordinate = pickCoordinate(info);
      if (!coordinate) return false;
      setSelectedVertex(vertex);
      const next = { ref: vertex, position: coordinate };
      dragRef.current = next;
      setDrag(next);
      return true;
    },
    [disabled],
  );

  const onDrag = useCallback((info: GeoPointerInfo): boolean => {
    const current = dragRef.current;
    if (!current) return false;
    const coordinate = pickCoordinate(info);
    if (!coordinate) return true;
    const next = { ref: current.ref, position: coordinate };
    dragRef.current = next;
    setDrag(next);
    return true;
  }, []);

  const onDragEnd = useCallback(
    (info: GeoPointerInfo): boolean => {
      const current = dragRef.current;
      if (!current) return false;
      const coordinate = pickCoordinate(info) ?? current.position;
      // A move that would cross the ring is refused outright and the vertex
      // snaps back. Persisting it and letting the server 422 on the next
      // region select would leave a region on screen that cannot be used.
      applyMutation(
        moveZoneVertex(
          zonesRef.current,
          current.ref.polygonId,
          current.ref.index,
          coordinate,
        ),
      );
      dragRef.current = null;
      setDrag(null);
      return true;
    },
    [applyMutation],
  );

  // ---------------------------------------------------------------------
  // Keyboard. Escape cancels, Enter closes, Backspace undoes a vertex,
  // Delete removes the selected handle.

  useEffect(() => {
    if (disabled) return;
    const onKeyDown = (event: KeyboardEvent) => {
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.isContentEditable ||
          target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.tagName === "SELECT")
      ) {
        return;
      }
      if (event.key === "Escape") {
        if (modeRef.current === "pan" && draftRef.current.length === 0) return;
        setMode("pan");
        event.preventDefault();
        return;
      }
      if (
        event.key === "Enter" &&
        modeRef.current === "draw" &&
        draftRef.current.length >= 3
      ) {
        commitCurrentDraft();
        event.preventDefault();
        return;
      }
      if (
        event.key === "Backspace" &&
        modeRef.current === "draw" &&
        draftRef.current.length > 0
      ) {
        undoLastVertex();
        event.preventDefault();
        return;
      }
      if (event.key === "Delete" && modeRef.current === "edit") {
        const vertex = selectedVertexRef.current;
        if (vertex) {
          if (
            applyMutation(
              deleteZoneVertex(
                zonesRef.current,
                vertex.polygonId,
                vertex.index,
              ),
            )
          ) {
            setSelectedVertex(null);
          }
        } else {
          const zoneId = editingZoneId;
          if (!zoneId) return;
          deleteZone(zoneId);
        }
        event.preventDefault();
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, [
    applyMutation,
    commitCurrentDraft,
    deleteZone,
    disabled,
    editingZoneId,
    setMode,
    undoLastVertex,
  ]);

  // ---------------------------------------------------------------------
  // Render inputs.

  // The dragged vertex is previewed in place rather than committed on every
  // frame, so a refused move never has to be undone in the persisted list.
  const renderZones = useMemo(() => {
    if (!drag) return zones;
    return zones.map((zone) => {
      if (zone.id !== drag.ref.polygonId) return zone;
      const open = openRing(zone.geometry.coordinates[0] ?? []);
      if (drag.ref.index < 0 || drag.ref.index >= open.length) return zone;
      open[drag.ref.index] = drag.position;
      return {
        ...zone,
        geometry: { type: "Polygon" as const, coordinates: [closeRing(open)] },
      };
    });
  }, [drag, zones]);

  const draftInvalid = useMemo(() => {
    if (drag) {
      const zone = renderZones.find(
        (candidate) => candidate.id === drag.ref.polygonId,
      );
      return zone
        ? !validateRing(zone.geometry.coordinates[0] ?? []).ok
        : false;
    }
    const preview = cursor ? [...draft, cursor] : draft;
    if (preview.length < 3) return false;
    return !validateRing(closeRing(preview)).ok;
  }, [cursor, draft, drag, renderZones]);

  const layers = useMemo(
    () =>
      buildDrawingLayers({
        zones: renderZones,
        draft,
        cursor: mode === "draw" ? cursor : null,
        editingZoneId: mode === "edit" ? editingZoneId : null,
        selectedVertex,
        draftInvalid,
      }),
    [
      cursor,
      draft,
      draftInvalid,
      editingZoneId,
      mode,
      renderZones,
      selectedVertex,
    ],
  );

  const cursorStyle = useMemo(() => {
    if (disabled) return null;
    if (drag) return "grabbing" as const;
    if (mode === "draw") return "crosshair" as const;
    if (mode === "edit") return "pointer" as const;
    return null;
  }, [disabled, drag, mode]);

  const handlers = useMemo<GeoDrawingHandlers>(
    () => ({ onClick, onHover, onDragStart, onDrag, onDragEnd }),
    [onClick, onDrag, onDragEnd, onDragStart, onHover],
  );

  return {
    mode,
    setMode,
    layers,
    handlers,
    controllerOverrides: {
      // Dragging a vertex must not also pan the map, and the close-by-double-
      // click gesture must not also zoom.
      dragPan: mode !== "edit",
      doubleClickZoom: mode !== "draw",
    },
    cursorStyle,
    draft,
    draftInvalid,
    editingZoneId,
    setEditingZoneId,
    selectedVertex,
    error,
    clearError: useCallback(() => setError(null), []),
    canDraw: !disabled && zones.length < MAX_DRAWN_ZONES,
    commitCurrentDraft,
    cancelDraft,
    undoLastVertex,
    deleteZone,
    renameZone,
    toggleZone,
    setZoneTone,
  };
}
