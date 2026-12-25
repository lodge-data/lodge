import type { OrthographicViewState } from "@deck.gl/core";
import {
  type GpuNodeDatum,
} from "./network-gpu-scene";
import {
  gpuEdgeLodLimitForZoom,
} from "@lodge-labs/gpu-graph";

export interface ViewState {
  target: [number, number, number];
  zoom: number;
}

export interface Size {
  width: number;
  height: number;
}

export interface RenderViewState {
  edgeLodLimit: number | null;
  includeAllLabels: boolean;
}

export const NODE_LAYER_ID = "network-gpu-nodes";
export const EDGE_LAYER_ID = "network-gpu-edges";
export const EDGE_ARROW_LAYER_ID = "network-gpu-edge-arrows";
export const LABEL_LAYER_ID = "network-gpu-labels";

export const DEFAULT_VIEW_STATE: ViewState = { target: [0, 0, 0], zoom: 1 };
export const INITIAL_RENDER_ZOOM = -3;
export const NODE_PICKING_RADIUS_PX = 8;
export const DRAG_CLICK_RECOVERY_THRESHOLD_PX = 10;
export const MIN_VIEW_ZOOM = -8;
export const MAX_VIEW_ZOOM = 10;
export const MAX_DEVICE_PIXEL_RATIO = 2;

export interface DragState {
  nodeId: string;
  startScreen: [number, number];
  lastScreen: [number, number];
  originalWorld: [number, number];
  pointerOffset: [number, number];
  world: [number, number];
}

export function isGpuNodeDatum(value: unknown): value is GpuNodeDatum {
  return (
    typeof value === "object" &&
    value !== null &&
    "id" in value &&
    "position" in value
  );
}

export function fitViewState(
  bounds: { minX: number; minY: number; maxX: number; maxY: number },
  size: Size,
): ViewState {
  const centerX = (bounds.minX + bounds.maxX) / 2;
  const centerY = (bounds.minY + bounds.maxY) / 2;
  const spanX = Math.max(1, bounds.maxX - bounds.minX);
  const spanY = Math.max(1, bounds.maxY - bounds.minY);
  const usableWidth = Math.max(1, size.width * 0.82);
  const usableHeight = Math.max(1, size.height * 0.82);
  const scale = Math.max(
    0.01,
    Math.min(usableWidth / spanX, usableHeight / spanY),
  );
  return {
    target: [centerX, centerY, 0],
    zoom: Math.log2(scale),
  };
}

export function normalizeViewState(raw: unknown): ViewState {
  if (!raw || typeof raw !== "object") return DEFAULT_VIEW_STATE;
  const maybe = raw as Partial<OrthographicViewState>;
  const target = Array.isArray(maybe.target)
    ? maybe.target
    : DEFAULT_VIEW_STATE.target;
  const x =
    typeof target[0] === "number" ? target[0] : DEFAULT_VIEW_STATE.target[0];
  const y =
    typeof target[1] === "number" ? target[1] : DEFAULT_VIEW_STATE.target[1];
  const z =
    typeof target[2] === "number" ? target[2] : DEFAULT_VIEW_STATE.target[2];
  const zoom = normalizeZoom(maybe);
  return { target: [x, y, z], zoom };
}

export function normalizeZoom(
  viewState: Partial<OrthographicViewState>,
): number {
  if (typeof viewState.zoom === "number") return viewState.zoom;
  if (Array.isArray(viewState.zoom)) {
    const [zoomX, zoomY] = viewState.zoom;
    if (typeof zoomX === "number" && typeof zoomY === "number") {
      return Math.min(zoomX, zoomY);
    }
  }
  if (
    typeof viewState.zoomX === "number" &&
    typeof viewState.zoomY === "number"
  ) {
    return Math.min(viewState.zoomX, viewState.zoomY);
  }
  return DEFAULT_VIEW_STATE.zoom;
}

export function cappedDevicePixelRatio(): number {
  const ratio = window.devicePixelRatio;
  if (!Number.isFinite(ratio) || ratio <= 1) return 1;
  return Math.min(MAX_DEVICE_PIXEL_RATIO, ratio);
}

export function renderViewStateForZoom(zoom: number): RenderViewState {
  return {
    edgeLodLimit: gpuEdgeLodLimitForZoom(zoom),
    includeAllLabels: zoom > 1.5,
  };
}

export function renderViewStatesEqual(
  a: RenderViewState,
  b: RenderViewState,
): boolean {
  return (
    a.edgeLodLimit === b.edgeLodLimit &&
    a.includeAllLabels === b.includeAllLabels
  );
}
