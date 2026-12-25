/**
 * MapLibre owns the map canvas and camera; deck.gl draws the analytical
 * overlay above it.
 * Keeping the two render passes separate is deliberate: a building or terrain
 * tile must never hide the entity, alert, route, or vehicle the operator is
 * reading.
 *
 *   - deck's marks are always visible above the grey basemap, which is the
 *     correct analysis stance for an operational map: an occluded entity reads as a
 *     missing entity, not as a physically hidden building;
 *   - the two share one camera by construction, so there is no frame in which
 *     the dots and the ground disagree about where north is.
 *
 * THE CAMERA MOVED HOUSE, AND THE PANE STILL NEEDS IT. MapLibre's map is now
 * the authority on where the camera is, but the pane's labels, clusters and
 * window requests are all functions of the viewport, so the camera is mirrored
 * back into React state on every move. The mirror is one-way at a time: an
 * update that came FROM the map is not written back to it, or a drag would
 * fight itself for the length of the gesture.
 *
 * WHAT IS DELIBERATELY NOT HERE: any path that hands MapLibre a URL this app did
 * not proxy. The style document is audited before it is loaded and every request
 * MapLibre makes is filtered (see ``geoMapStyle`` and ``geoMapRequest``).
 */

import { useEffect, useRef } from "react";
import type { Dispatch, MutableRefObject, SetStateAction } from "react";
import { AttributionControl, Map as MapLibreMap } from "maplibre-gl";
import "./maplibreWorker";
import { GeoDeckMap } from "./geoDeckMap";

import { MapboxOverlay } from "@deck.gl/mapbox";
import type { Layer, MapViewState } from "@deck.gl/core";

import { cappedDevicePixelRatio } from "@lodge-labs/gpu-graph";
import { ANNOTATION_HANDLE_LAYER_ID } from "./annotations/layers";
import {
  DRAWING_PICKING_RADIUS,
  VERTEX_HANDLE_LAYER_ID,
} from "./drawing/layers";
import type { GeoPointerInfo } from "./drawing/types";
import type { GeoDrawingHandlers } from "./drawing/useGeoDrawing";
import { GEO_MAX_ZOOM } from "./geoBasemap";
import { MAX_PITCH } from "./geoCamera";
import { applyGeoAttribution } from "./geoMapAttribution";
import { geoTransformRequest } from "./geoMapRequest";
import type { GeoStyleDocument } from "./geoMapStyle";
import { readGeoCamera, sameGeoCamera } from "./geoCameraSync";
import { sampleTerrainElevation } from "./geoElevation";

export interface UseGeoMapLibreParams {
  containerRef: MutableRefObject<HTMLDivElement | null>;
  mapRef: MutableRefObject<MapLibreMap | null>;
  overlayRef: MutableRefObject<MapboxOverlay | null>;
  /** Shared with layer-local selection callbacks so a secondary gesture can
   *  never select an entity before the overlay-level handler sees it. */
  secondaryGestureState: { active: boolean };
  webglAvailable: boolean;
  setWebglAvailable: Dispatch<SetStateAction<boolean>>;
  /** The prepared style document. Never null -- an unconfigured deployment
   *  gets a blank one -- so the map, and with it the camera and every mark the
   *  graph draws, exists in every deployment state. */
  style: GeoStyleDocument;
  /** The proxy prefix every request this map makes must sit under. */
  requestPrefix: string | readonly string[];
  /** The camera the pane wants. Written to the map only when it differs from
   *  what the map last reported, which is what keeps a drag from fighting the
   *  state it is producing. */
  viewState: MapViewState;
  setViewState: Dispatch<SetStateAction<MapViewState>>;
  size: { width: number; height: number };
  /** Memoized by the caller: deck compares a layer's data by reference, so a
   *  fresh array per render re-uploads every attribute. */
  layers: Layer[];
  /** Whether the map may be panned by dragging. False while a region is being
   *  drawn or edited, where a drag is a vertex move rather than a pan. */
  dragPan: boolean;
  doubleClickZoom: boolean;
  cursor: string | null;
  /** Deck-level pointer callbacks: the empty-ground click that clears the
   *  selection, and the drawing handlers' click and hover. */
  onClick: (info: GeoPointerInfo) => boolean;
  onHover: (info: GeoPointerInfo) => void;
  /** Return true when a picked object owns the browser context-menu gesture. */
  onContextMenu?: (info: GeoPointerInfo, event: MouseEvent) => boolean;
  /** A request the map made and failed, by status and URL. MapLibre reports
   *  these only as error events, and they are the pane's only view of a tile's
   *  status now that the map owns tile loading. */
  onRequestFailed: (status: number, url: string) => void;
  /** The terrain height under the camera CENTRE, in metres, which is the one
   *  scalar deck offsets its whole scene by. The pane needs it to put marks on
   *  the ground rather than on that plane; see ``geoElevation``. */
  onScenePlane: (metres: number) => void;
  /** Fired once the map instance exists and its style work can begin. A REF
   *  is not a render signal, so an effect guarding on ``mapRef.current`` runs
   *  once against null and never again unless its own deps happen to change. */
  onMapReady?: () => void;
  /** Vertex dragging. Driven from raw canvas events rather than through deck,
   *  because MapLibre emits no drag events at all while ``dragPan`` is off,
   *  which is exactly when a vertex drag happens. */
  dragHandlers: GeoDrawingHandlers | null;
}

/** The layers whose marks can start a drag: drawn-zone and annotation vertices. */
const DRAG_HANDLE_LAYER_IDS = [VERTEX_HANDLE_LAYER_ID, ANNOTATION_HANDLE_LAYER_ID];

export function useGeoMapLibre({
  containerRef,
  mapRef,
  overlayRef,
  secondaryGestureState,
  webglAvailable,
  setWebglAvailable,
  style,
  requestPrefix,
  viewState,
  setViewState,
  size,
  layers,
  dragPan,
  doubleClickZoom,
  cursor,
  onClick,
  onHover,
  onContextMenu,
  onRequestFailed,
  onScenePlane,
  onMapReady,
  dragHandlers,
}: UseGeoMapLibreParams) {
  // The last camera the MAP reported. The sync effect below refuses to write a
  // view state back to the map when it is this one, which is what stops the
  // mirror from oscillating for the length of a drag.
  const reportedCameraRef = useRef<MapViewState | null>(null);
  // The style the map is currently showing, and the attribution control that
  // belongs to it. Declared here rather than beside their effects because the
  // construction effect below has to seed both.
  const appliedStyleRef = useRef<GeoStyleDocument | null>(null);
  const attributionRef = useRef<AttributionControl | null>(null);
  // Latest-value refs for the pointer callbacks. They are handed to deck once,
  // at construction of the overlay's props, and a new identity per render would
  // otherwise churn the overlay props on every frame of a gesture.
  const onClickRef = useRef(onClick);
  const onHoverRef = useRef(onHover);
  const onContextMenuRef = useRef(onContextMenu);
  const onRequestFailedRef = useRef(onRequestFailed);
  const onScenePlaneRef = useRef(onScenePlane);
  const onMapReadyRef = useRef(onMapReady);
  const setViewStateRef = useRef(setViewState);
  useEffect(() => {
    onClickRef.current = onClick;
    onHoverRef.current = onHover;
    onContextMenuRef.current = onContextMenu;
    onRequestFailedRef.current = onRequestFailed;
    onScenePlaneRef.current = onScenePlane;
    onMapReadyRef.current = onMapReady;
    setViewStateRef.current = setViewState;
  }, [
    onClick,
    onContextMenu,
    onHover,
    onMapReady,
    onRequestFailed,
    onScenePlane,
    setViewState,
  ]);

  // --- construction --------------------------------------------------------
  // Constructed exactly once, and only once there is a style and a prefix to
  // constrain its requests with. Rebuilding it on a callback identity change
  // would reset the camera to the default view, which on a map means jumping
  // from the facility the operator was reading back out to the whole planet.
  useEffect(() => {
    const container = containerRef.current;
    if (!container || mapRef.current) return;
    if (!webglAvailable) return;
    const initial = reportedCameraRef.current ?? viewState;
    let map: MapLibreMap;
    try {
      map = new GeoDeckMap({
        container,
        style: style as never,
        center: [initial.longitude, initial.latitude],
        zoom: initial.zoom,
        pitch: initial.pitch ?? 0,
        bearing: initial.bearing ?? 0,
        minZoom: 0,
        maxZoom: GEO_MAX_ZOOM,
        maxPitch: MAX_PITCH,
        // The map's own control is declined here and added below instead. It
        // is not optional -- see ``applyGeoAttribution`` -- but WHICH credits
        // it has to supply depends on the style, and MapLibre offers no way to
        // change a mounted control's custom attribution. Constructed once with
        // the credits of the blank style the map starts on, it would go on
        // omitting them after the real style loaded.
        attributionControl: false,
        // The MapLibre wordmark is the library's, not a data credit, and the
        // pane has no room for it. The DATA credits above are the ones the
        // licences require and they stay.
        maplibreLogo: false,
        // Every request MapLibre makes, filtered and credentialed. See
        // ``geoMapRequest`` for why an off-prefix URL is blocked rather than
        // passed through uncredentialed.
        transformRequest: (url: string) =>
          geoTransformRequest(url, requestPrefix, (blocked) => {
            console.warn(
              "geographic map: blocked an off-proxy request",
              blocked,
            );
          }),
        // Antialiasing is what keeps the building extrusions from crawling
        // along their edges during a rotate. It is off by default because it
        // costs fill rate, and a city of boxes is exactly the case that needs
        // it.
        canvasContextAttributes: { antialias: true },
        pixelRatio: cappedDevicePixelRatio(),
        // The proxy already answers with a week of cache and an ETag, and a
        // tile is immutable for a source token. Re-requesting on expiry would
        // spend the shared per-project rate budget re-fetching bytes the
        // browser already holds.
        refreshExpiredTiles: false,
      });
    } catch (error) {
      console.warn("geographic map: MapLibre init failed", error);
      setWebglAvailable(false);
      return;
    }
    mapRef.current = map;
    onMapReadyRef.current?.();
    applyGeoAttribution(map, style, attributionRef);
    appliedStyleRef.current = style;

    const overlay = new MapboxOverlay({
      // Do not share MapLibre's depth buffer. Interleaving made valid entity
      // coordinates appear underground when a pitched 3D building or terrain
      // tile wrote depth in front of them. This overlay is the analytical
      // foreground; the basemap remains the contextual background.
      interleaved: false,
      layers,
      // Same tolerance the relational pane uses: a 6px vertex handle is not
      // grabbable on a trackpad without a few pixels of slack.
      pickingRadius: DRAWING_PICKING_RADIUS,
      onClick: (info) => {
        const pointer = info as GeoPointerInfo;
        if (secondaryGestureState.active || pointer.srcEvent?.button === 2) {
          return true;
        }
        return onClickRef.current(pointer);
      },
      onHover: (info) => {
        // No hover while the camera moves. A drag sweeps the pointer across
        // every shape on its path, and treating each as hovered lit them up
        // and opened their cards mid-pan, which read as the drag selecting
        // what it started on.
        if (map.isMoving()) return;
        onHoverRef.current(info as GeoPointerInfo);
      },
    });
    overlayRef.current = overlay;
    map.addControl(overlay);

    // DEV ONLY: a handle for browser verification.
    //
    // Whether this pane WORKS is not a question a screenshot can answer -- a
    // blank grey rectangle and a correctly-rendered grey city are the same
    // pixels. The honest witness is ``map.queryRenderedFeatures``, which needs
    // the instance, and a style can rewrite perfectly while naming nothing at
    // all: valid document, zero geometry, no error anywhere.
    //
    // Stripped from production builds by the constant-folded ``import.meta.env
    // .DEV`` guard, so this costs the shipped bundle nothing.
    if (import.meta.env.DEV) {
      (window as unknown as Record<string, unknown>).__lodgeGeoMap = map;
      (window as unknown as Record<string, unknown>).__lodgeGeoDeck = overlay;
    }

    // The scene plane is the ground height under the camera centre, and it is
    // what the interim elevation matrix corrects unsampled marks against.
    // The camera center elevation is a fallback, not a reliable ground sample
    // on every MapLibre terrain/style combination. Ask the public terrain query
    // first so an unsampled marker is placed onto the same surface the map is
    // drawing instead of sinking below it.
    const reportScenePlane = () => {
      const center = map.getCenter();
      const queried = sampleTerrainElevation(map, [center.lng, center.lat]);
      const fallback = map.getCenterElevation();
      const plane = queried ?? fallback;
      onScenePlaneRef.current(
        typeof plane === "number" && Number.isFinite(plane) ? plane : 0,
      );
    };

    // The deck overlay reads MapLibre's camera itself on every frame, so the
    // drawn map follows a gesture with no help from React. Committing the
    // camera to React state on each ``move`` frame re-rendered the whole
    // canvas and rebuilt every layer sixty times a second, which is what made
    // a pan or a zoom stutter. The camera is tracked per frame (so the camera
    // effect below never writes a stale one back mid-gesture) and committed
    // once, when the motion ends. Everything keyed on it already steps: the
    // label camera is quantized, clusters key on the floored zoom, and the
    // viewport report is debounced.
    const trackMove = () => {
      reportedCameraRef.current = readGeoCamera(map);
    };
    const commitCamera = () => {
      const camera = readGeoCamera(map);
      reportedCameraRef.current = camera;
      setViewStateRef.current(camera);
      reportScenePlane();
    };
    // Whatever was hovered when a gesture starts stops being hovered: the
    // pointer is now moving the map, not pointing at a shape.
    const clearHover = () =>
      onHoverRef.current({ layer: null, object: undefined, pixel: null });
    map.on("move", trackMove);
    map.on("moveend", commitCamera);
    map.on("movestart", clearHover);
    // AND AGAIN WHEN THE MAP SETTLES, which is not a refinement -- it is the
    // difference between the right plane and the PREVIOUS CAMERA'S plane.
    // MapLibre updates center elevation after the new camera's terrain arrives,
    // after ``move`` has already fired, so a matrix built
    // only on ``move`` is a whole camera movement behind. Measured on the review
    // stack before this: zooming 10 -> 12 left the matrix holding 206.7 m while
    // the plane had become 181.4 m, and every zoom step shifted the marks against
    // the ground under them.
    //
    // ``idle`` rather than ``render``: render fires per frame and would set
    // state on every one of them, where the plane changes once per settle.
    map.on("idle", reportScenePlane);
    map.on("terrain", reportScenePlane);
    // A style, tile or glyph failure must not blank the map; only a context
    // loss does, and that arrives as a webglcontextlost event rather than here.
    //
    // It is also the pane's ONLY view of a request's status. MapLibre wraps a
    // failed fetch in an AJAXError carrying the status and the URL, and the
    // pane has to tell a 410 (the deployment's source changed, reload the
    // configuration) from a 403 (this project may not use this host) from a
    // 503 (a blip that must not tear a working map down).
    map.on("error", (event) => {
      const failure = event.error as { status?: number; url?: string };
      if (typeof failure?.status === "number" && failure.status > 0) {
        onRequestFailedRef.current(failure.status, failure.url ?? "");
        return;
      }
      console.warn("geographic map: MapLibre error", event.error);
    });
    const canvas = map.getCanvas();
    const handleContextLost = () => setWebglAvailable(false);
    const handlePointerDown = (event: PointerEvent) => {
      // Own a secondary gesture until the next primary gesture starts. Deck's
      // synthetic click may run after the browser's ``contextmenu`` event, so
      // clearing this on pointer-up or context-menu lets that trailing click
      // select the entity and immediately replace the menu with the inspector.
      secondaryGestureState.active = event.button === 2;
    };
    const handleContextMenu = (event: MouseEvent) => {
      const rect = canvas.getBoundingClientRect();
      const picked = overlay.pickObject({
        x: event.clientX - rect.left,
        y: event.clientY - rect.top,
        radius: DRAWING_PICKING_RADIUS,
      });
      if (
        picked &&
        onContextMenuRef.current?.(picked as GeoPointerInfo, event)
      ) {
        event.preventDefault();
        event.stopPropagation();
      }
    };
    canvas.addEventListener("webglcontextlost", handleContextLost);
    canvas.addEventListener("pointerdown", handlePointerDown, true);
    canvas.addEventListener("contextmenu", handleContextMenu);

    return () => {
      canvas.removeEventListener("webglcontextlost", handleContextLost);
      canvas.removeEventListener("pointerdown", handlePointerDown, true);
      canvas.removeEventListener("contextmenu", handleContextMenu);
      map.off("move", trackMove);
      map.off("moveend", commitCamera);
      map.off("movestart", clearHover);
      map.off("idle", reportScenePlane);
      map.off("terrain", reportScenePlane);
      overlayRef.current = null;
      mapRef.current = null;
      // ``map.remove()`` below detaches the attribution control, so the ref
      // would otherwise survive holding a control bound to a DESTROYED map.
      // The next mount's ``applyGeoAttribution`` would then call
      // ``removeControl`` on it and MapLibre would dereference the map it no
      // longer has. That is not hypothetical: React's development double-mount
      // takes this path on every single load, and context-loss recovery takes
      // it in production.
      attributionRef.current = null;
      if (import.meta.env.DEV) {
        // A handle outliving its map is worse than no handle: the next check
        // would query a removed instance and read its silence as an answer.
        delete (window as unknown as Record<string, unknown>).__lodgeGeoMap;
        delete (window as unknown as Record<string, unknown>).__lodgeGeoDeck;
      }
      // ``remove`` takes the overlay's deck instance down with it, so the
      // overlay is not finalized separately: doing both double-frees the GL
      // resources deck allocated inside the map's context.
      map.remove();
    };
    // Re-runs only when the map becomes constructible. Everything live is
    // driven by the effects below.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [webglAvailable]);

  // --- style ---------------------------------------------------------------
  // A theme switch or a source change produces a whole new prepared document.
  // ``diff: false`` rather than MapLibre's differ: our injected terrain source
  // and extrusion layer are not in the upstream document, and a diff that
  // reconciles them against a style that never had them is a class of bug with
  // no visible symptom until a layer quietly stops being there.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (appliedStyleRef.current === style) return;
    appliedStyleRef.current = style;
    map.setStyle(style as never, { diff: false });
    // Re-stated with the new style, because which credits the pane has to
    // supply is a property of the style that just loaded.
    applyGeoAttribution(map, style, attributionRef);
  }, [mapRef, style]);

  // --- camera --------------------------------------------------------------
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    // Everything the map itself produced is already on screen. Writing it back
    // would restart the very gesture that produced it.
    if (sameGeoCamera(reportedCameraRef.current, viewState)) return;
    reportedCameraRef.current = viewState;
    map.jumpTo({
      center: [viewState.longitude, viewState.latitude],
      zoom: viewState.zoom,
      pitch: viewState.pitch ?? 0,
      bearing: viewState.bearing ?? 0,
    });
  }, [mapRef, viewState]);

  // --- size ----------------------------------------------------------------
  // MapLibre does not observe its container. The pane already does, so the
  // measurement is handed over rather than observed twice.
  useEffect(() => {
    if (size.width === 0 || size.height === 0) return;
    mapRef.current?.resize();
  }, [mapRef, size.height, size.width]);

  // --- layers --------------------------------------------------------------
  useEffect(() => {
    overlayRef.current?.setProps({ layers });
  }, [layers, overlayRef]);

  // --- gestures ------------------------------------------------------------
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    if (dragPan) map.dragPan.enable();
    else map.dragPan.disable();
    if (doubleClickZoom) map.doubleClickZoom.enable();
    else map.doubleClickZoom.disable();
  }, [doubleClickZoom, dragPan, mapRef]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    // Set on the map canvas rather than through deck's ``getCursor``. MapLibre
    // owns the map gesture cursor; deck's transparent overlay owns picking.
    map.getCanvas().style.cursor = cursor ?? "";
  }, [cursor, mapRef]);

  // Vertex dragging. MapLibre emits ``drag`` only while ``dragPan`` is enabled,
  // and a vertex drag happens precisely when it is not, so the gesture is read
  // off the canvas directly and picked through the overlay.
  useEffect(() => {
    const map = mapRef.current;
    const overlay = overlayRef.current;
    if (!map || !overlay || !dragHandlers) return;
    const canvas = map.getCanvas();
    let dragging = false;

    const pointerInfo = (event: MouseEvent): GeoPointerInfo => {
      const rect = canvas.getBoundingClientRect();
      const x = event.clientX - rect.left;
      const y = event.clientY - rect.top;
      // Only a vertex handle can start or carry a drag. Picking every layer
      // here ran a synchronous GPU pick over thousands of shapes on each
      // mousedown, which stalled the first frame of every pan.
      const picked = overlay.pickObject({
        x,
        y,
        radius: DRAWING_PICKING_RADIUS,
        layerIds: DRAG_HANDLE_LAYER_IDS,
      });
      const ground = map.unproject([x, y]);
      return {
        coordinate: [ground.lng, ground.lat],
        object: picked?.object,
        layer: picked?.layer ? { id: picked.layer.id } : null,
      };
    };

    const handleDown = (event: MouseEvent) => {
      // Primary button only: a right-drag is the rotate gesture.
      if (event.button !== 0) return;
      if (dragHandlers.onDragStart(pointerInfo(event))) {
        dragging = true;
        event.preventDefault();
        event.stopPropagation();
      }
    };
    // On the window rather than the canvas, so a drag that leaves the pane
    // still tracks and still ENDS. Released outside a canvas listener, the
    // vertex would stay attached to the pointer.
    const handleMove = (event: MouseEvent) => {
      if (dragging) dragHandlers.onDrag(pointerInfo(event));
    };
    const handleUp = (event: MouseEvent) => {
      if (!dragging) return;
      dragging = false;
      dragHandlers.onDragEnd(pointerInfo(event));
    };

    canvas.addEventListener("mousedown", handleDown, { capture: true });
    window.addEventListener("mousemove", handleMove);
    window.addEventListener("mouseup", handleUp);
    return () => {
      canvas.removeEventListener("mousedown", handleDown, { capture: true });
      window.removeEventListener("mousemove", handleMove);
      window.removeEventListener("mouseup", handleUp);
    };
  }, [dragHandlers, mapRef, overlayRef]);
}
