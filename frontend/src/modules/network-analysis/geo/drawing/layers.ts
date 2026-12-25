/**
 * deck.gl layers for drawn regions, the in-progress ring, and vertex handles.
 *
 * ``buildDrawingLayers`` is carried over from
 * ``fe8b75463^:frontend/src/modules/geographic/MapCanvas2DLayerBuilders.ts``
 * together with its colour constants, and extended with the two things the
 * retired workspace did not have because it could not edit a closed region:
 * the rubber band from the last placed vertex to the cursor, and the draggable
 * vertex handles.
 *
 * ``@deck.gl/editable-layers`` does not exist on npm, so the handles are a
 * plain ``ScatterplotLayer`` whose ``object`` carries the addressed vertex.
 * That is the whole editing mechanism: deck picks the handle, the reducer
 * moves the ring position it names.
 */

import type { Layer } from "@deck.gl/core";
import { PathLayer, PolygonLayer, ScatterplotLayer, TextLayer } from "@deck.gl/layers";
import { GEO_OVERLAY_PARAMETERS } from "../geoDepth";
import { openRing } from "./ring";
import type { DrawnPolygon, GeoRegionTone, LngLat, VertexRef } from "./types";

const IN_PROGRESS_STROKE: [number, number, number, number] = [10, 132, 255, 220];
const INVALID_STROKE: [number, number, number, number] = [239, 68, 68, 230];
const HANDLE_FILL: [number, number, number, number] = [255, 255, 255, 235];
const HANDLE_STROKE: [number, number, number, number] = [10, 132, 255, 235];
const HANDLE_SELECTED_FILL: [number, number, number, number] = [10, 132, 255, 235];
const LABEL_BACKGROUND: [number, number, number, number] = [18, 20, 28, 235];
const REGION_RGB: Record<GeoRegionTone, [number, number, number]> = {
  amber: [245, 158, 11],
  blue: [56, 189, 248],
  red: [239, 68, 68],
  green: [16, 185, 129],
  slate: [120, 144, 156],
};

function regionColor(zone: DrawnPolygon, alpha: number): [number, number, number, number] {
  const fallback = zone.use_as_filter ? "amber" : "slate";
  return [...REGION_RGB[zone.tone ?? fallback], alpha];
}
/** Analyst-authored overlays are screen-space work, not terrain geometry.
 * Disable depth testing so hills and extruded buildings cannot bury a region
 * the operator is actively drawing or editing. */

/** Layer id prefix every drawing layer shares, so the pane can route picks. */
export const DRAWING_LAYER_PREFIX = "geo-drawing";

export const DRAWN_ZONES_LAYER_ID = `${DRAWING_LAYER_PREFIX}-zones`;
export const DRAWN_ZONE_OUTLINES_LAYER_ID = `${DRAWING_LAYER_PREFIX}-zone-outlines`;
export const DRAFT_PATH_LAYER_ID = `${DRAWING_LAYER_PREFIX}-draft`;
export const DRAFT_VERTICES_LAYER_ID = `${DRAWING_LAYER_PREFIX}-draft-vertices`;
export const VERTEX_HANDLE_LAYER_ID = `${DRAWING_LAYER_PREFIX}-handles`;

/**
 * Deck-level ``pickingRadius`` for the geographic pane, set once on the Deck in
 * ``useGeoDeckLifecycle``. A vertex handle is a 6px dot; grabbing it on a
 * trackpad without a few pixels of tolerance is a coordination test, not an
 * edit.
 */
export const DRAWING_PICKING_RADIUS = 8;

export interface DrawingLayerOptions {
  /** Closed regions to render. */
  zones: readonly DrawnPolygon[];
  /** Open vertex list of the region currently being drawn. */
  draft: readonly LngLat[];
  /** Live cursor position, for the rubber band. */
  cursor: LngLat | null;
  /** Zone whose vertices are editable, if any. */
  editingZoneId: string | null;
  /** Handle currently selected, rendered filled. */
  selectedVertex: VertexRef | null;
  /**
   * True when the ring as currently drawn would be refused. The outline turns
   * red the moment the crossing appears, not when the analyst tries to save.
   */
  draftInvalid: boolean;
}

export function buildDrawingLayers(options: DrawingLayerOptions): Layer[] {
  const { zones, draft, cursor, editingZoneId, selectedVertex, draftInvalid } = options;
  const out: Layer[] = [];

  if (zones.length > 0) {
    out.push(
      new PolygonLayer<DrawnPolygon>({
        id: DRAWN_ZONES_LAYER_ID,
        data: zones as DrawnPolygon[],
        getPolygon: (d) => d.geometry.coordinates[0] ?? [],
        getFillColor: (d) => regionColor(d, d.use_as_filter ? 80 : 60),
        getLineColor: (d) => regionColor(d, d.use_as_filter ? 220 : 200),
        lineWidthUnits: "pixels",
        getLineWidth: (d) => (d.id === editingZoneId ? 3 : 2),
        stroked: true,
        filled: true,
        // The fill may cover thousands of entities. It is deliberately not a
        // hit target so objects inside the region remain directly selectable;
        // the outline and label below select the region itself.
        pickable: false,
        parameters: GEO_OVERLAY_PARAMETERS,
        updateTriggers: {
          getLineWidth: editingZoneId,
        },
      }),
    );
    out.push(
      new PathLayer<DrawnPolygon>({
        id: DRAWN_ZONE_OUTLINES_LAYER_ID,
        data: zones as DrawnPolygon[],
        getPath: (zone) => zone.geometry.coordinates[0] ?? [],
        getColor: (zone) => regionColor(zone, zone.use_as_filter ? 220 : 200),
        getWidth: (zone) => (zone.id === editingZoneId ? 5 : 3),
        widthUnits: "pixels",
        pickable: true,
        parameters: GEO_OVERLAY_PARAMETERS,
        updateTriggers: { getWidth: editingZoneId },
      }),
    );
    out.push(
      new TextLayer<DrawnPolygon>({
        id: `${DRAWN_ZONES_LAYER_ID}-labels`,
        data: zones as DrawnPolygon[],
        getPosition: (zone) => ringCenter(zone.geometry.coordinates[0] ?? []),
        getText: (zone) => zone.name,
        getSize: 12,
        sizeUnits: "pixels",
        getColor: [255, 255, 255, 255],
        getBackgroundColor: LABEL_BACKGROUND,
        background: true,
        backgroundPadding: [5, 3],
        pickable: true,
        parameters: GEO_OVERLAY_PARAMETERS,
      }),
    );
  }

  // The draft outline plus the rubber band to the cursor, as one path: the
  // analyst is looking at the shape the next click commits, not at the shape
  // they have already clicked.
  const draftPath: LngLat[] = cursor ? [...draft, cursor] : [...draft];
  if (draftPath.length >= 2) {
    // Close the preview once there is enough of a ring to close, so the fold
    // that a crossing would create is visible before the click that makes it.
    const preview = draftPath.length >= 3 ? [...draftPath, draftPath[0]] : draftPath;
    out.push(
      new PathLayer<{ path: LngLat[] }>({
        id: DRAFT_PATH_LAYER_ID,
        data: [{ path: preview }],
        getPath: (d) => d.path,
        getColor: draftInvalid ? INVALID_STROKE : IN_PROGRESS_STROKE,
        getWidth: 2,
        widthUnits: "pixels",
        updateTriggers: { getColor: draftInvalid },
        parameters: GEO_OVERLAY_PARAMETERS,
      }),
    );
  }
  if (draft.length > 0) {
    out.push(
      new ScatterplotLayer<{ position: LngLat; index: number }>({
        id: DRAFT_VERTICES_LAYER_ID,
        data: draft.map((position, index) => ({ position, index })),
        getPosition: (d) => d.position,
        getRadius: 5,
        radiusUnits: "pixels",
        getFillColor: (d) => (d.index === 0 ? HANDLE_SELECTED_FILL : HANDLE_FILL),
        getLineColor: HANDLE_STROKE,
        getLineWidth: 1.5,
        lineWidthUnits: "pixels",
        stroked: true,
        filled: true,
        // The first vertex is a click target: clicking it closes the ring.
        pickable: true,
        parameters: GEO_OVERLAY_PARAMETERS,
      }),
    );
  }

  if (editingZoneId) {
    const zone = zones.find((candidate) => candidate.id === editingZoneId);
    if (zone) {
      const handles = openRing(zone.geometry.coordinates[0] ?? []).map(
        (position, index) => ({ position, polygonId: zone.id, index }),
      );
      out.push(
        new ScatterplotLayer<VertexRef & { position: LngLat }>({
          id: VERTEX_HANDLE_LAYER_ID,
          data: handles,
          getPosition: (d) => d.position,
          getRadius: 6,
          radiusUnits: "pixels",
          // A handle you cannot hit is not a handle, and a handle so large it
          // hides the corner it marks is not one either. The drawn radius
          // stays small; the hit tolerance comes from Deck's own
          // ``pickingRadius``, set to DRAWING_PICKING_RADIUS in
          // ``useGeoDeckLifecycle``.
          radiusMinPixels: 6,
          getFillColor: (d) =>
            selectedVertex &&
            selectedVertex.polygonId === d.polygonId &&
            selectedVertex.index === d.index
              ? HANDLE_SELECTED_FILL
              : HANDLE_FILL,
          getLineColor: HANDLE_STROKE,
          getLineWidth: 1.5,
          lineWidthUnits: "pixels",
          stroked: true,
          filled: true,
          pickable: true,
          parameters: GEO_OVERLAY_PARAMETERS,
          updateTriggers: {
            getFillColor: [selectedVertex?.polygonId, selectedVertex?.index],
          },
        }),
      );
    }
  }

  return out;
}

function ringCenter(ring: readonly LngLat[]): LngLat {
  const first = ring[0];
  if (!first) return [0, 0];
  const last = ring[ring.length - 1];
  const count =
    last && ring.length > 1 && first[0] === last[0] && first[1] === last[1]
      ? ring.length - 1
      : ring.length;
  if (count <= 0) return first;
  const total = ring.slice(0, count).reduce<LngLat>(
    (sum, point) => [sum[0] + point[0], sum[1] + point[1]],
    [0, 0],
  );
  return [total[0] / count, total[1] / count];
}
