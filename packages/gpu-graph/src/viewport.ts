import type { OrthographicViewState } from "@deck.gl/core";
import { NODE_RADIUS_MAX_PX } from "./layers.ts";
import {
  gpuEdgeLodLimitForZoom,
  type ViewportBounds,
} from "./bounds.ts";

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
  localEdgeDetailEnabled: boolean;
}

export const DEFAULT_VIEW_STATE: ViewState = { target: [0, 0, 0], zoom: 1 };
export const LOCAL_DETAIL_ENTER_ZOOM = -1.25;
export const LOCAL_DETAIL_EXIT_ZOOM = -2.25;
export const LOCAL_DETAIL_ENTER_VIEWPORT_FRACTION = 0.46;
export const LOCAL_DETAIL_EXIT_VIEWPORT_FRACTION = 0.82;
export const DRAG_CLICK_RECOVERY_THRESHOLD_PX = 10;
export const CHROME_HIT_SLOP_PX = 10;
export const MIN_VIEW_ZOOM = -8;
export const MAX_VIEW_ZOOM = 10;
export const MAX_DEVICE_PIXEL_RATIO = 2;
export const INITIAL_RENDER_ZOOM = -3;
export const VIEWPORT_LABEL_REFRESH_DEBOUNCE_MS = 96;

export function cappedDevicePixelRatio(): number {
  const ratio = window.devicePixelRatio;
  if (!Number.isFinite(ratio) || ratio <= 1) return 1;
  return Math.min(MAX_DEVICE_PIXEL_RATIO, ratio);
}

/**
 * The zoom past which zooming in adds nothing but empty space.
 *
 * A node's drawn radius is clamped at ``NODE_RADIUS_MAX_PX``, so once the
 * largest node in view has reached it, further zoom grows the GAPS between
 * nodes and nothing else. Fitting is allowed up to that point and no further.
 *
 * Without this, fitting a small subset filled the viewport with it however few
 * nodes it had: two connected nodes were flung to opposite edges of the canvas
 * with five hundred pixels of nothing between them, which reads as a layout
 * problem rather than as the two-node graph it is.
 *
 * ``maxWorldRadius`` of zero (an empty or radius-less set) has no meaningful
 * cap, so the fit is left alone.
 */
export function fitZoomCap(maxWorldRadius: number): number {
  if (!(maxWorldRadius > 0)) return Number.POSITIVE_INFINITY;
  return Math.log2(NODE_RADIUS_MAX_PX / maxWorldRadius);
}

/** Frame ``bounds``, capped so the largest node in ``scene`` is not zoomed
 *  past the size it can draw at. Past that cap only the gaps between nodes
 *  grow, which is what flung a two-node fit to opposite edges of the canvas. */
export function fitSceneViewState(
  bounds: { minX: number; minY: number; maxX: number; maxY: number },
  scene: { nodeCount: number; nodeRadii: ArrayLike<number> },
  size: Size,
): ViewState {
  let maxRadius = 0;
  for (let index = 0; index < scene.nodeCount; index += 1) {
    const radius = scene.nodeRadii[index] ?? 0;
    if (radius > maxRadius) maxRadius = radius;
  }
  return fitViewState(bounds, size, { maxZoom: fitZoomCap(maxRadius) });
}

export function fitViewState(
  bounds: { minX: number; minY: number; maxX: number; maxY: number },
  size: Size,
  options: { maxZoom?: number } = {},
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
  // ``min``, so the cap can only ever pull the camera BACK. A set too large to
  // fit still fits; a set small enough to over-zoom stops at the cap and sits
  // centred in the viewport instead of being stretched across it.
  return {
    target: [centerX, centerY, 0],
    zoom: Math.min(Math.log2(scale), options.maxZoom ?? Number.POSITIVE_INFINITY),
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

export function pointsToSvgPath(
  points: Array<[number, number]>,
  close: boolean,
) {
  if (points.length === 0) return "";
  const [first, ...rest] = points;
  const body = rest.map((point) => `L ${point[0]} ${point[1]}`).join(" ");
  return `M ${first[0]} ${first[1]} ${body}${close ? " Z" : ""}`;
}

export function renderViewStateForViewport(
  zoom: number,
  viewportBounds: ViewportBounds | null,
  graphBounds: ViewportBounds | null,
  currentlyUsingLocalDetail = false,
): RenderViewState {
  return {
    edgeLodLimit: gpuEdgeLodLimitForZoom(zoom),
    // No zoom gate on labels any more, in either direction. Overlap decides
    // what is legible now, so withholding names until a user had zoomed
    // in was withholding exactly the information they were zooming to find.
    includeAllLabels: true,
    localEdgeDetailEnabled: shouldUseLocalEdgeDetail(
      zoom,
      viewportBounds,
      graphBounds,
      currentlyUsingLocalDetail,
    ),
  };
}

export function shouldUseLocalEdgeDetail(
  zoom: number,
  viewportBounds: ViewportBounds | null,
  graphBounds: ViewportBounds | null,
  currentlyUsingLocalDetail: boolean,
): boolean {
  const minZoom = currentlyUsingLocalDetail
    ? LOCAL_DETAIL_EXIT_ZOOM
    : LOCAL_DETAIL_ENTER_ZOOM;
  if (zoom < minZoom) return false;
  if (!viewportBounds || !graphBounds) return false;
  const graphWidth = graphBounds.maxX - graphBounds.minX;
  const graphHeight = graphBounds.maxY - graphBounds.minY;
  const viewportWidth = viewportBounds.maxX - viewportBounds.minX;
  const viewportHeight = viewportBounds.maxY - viewportBounds.minY;
  if (
    graphWidth <= 0 ||
    graphHeight <= 0 ||
    viewportWidth <= 0 ||
    viewportHeight <= 0
  ) {
    return false;
  }
  const viewportFraction = Math.min(
    viewportWidth / graphWidth,
    viewportHeight / graphHeight,
  );
  const threshold = currentlyUsingLocalDetail
    ? LOCAL_DETAIL_EXIT_VIEWPORT_FRACTION
    : LOCAL_DETAIL_ENTER_VIEWPORT_FRACTION;
  return viewportFraction <= threshold;
}

export function renderViewStatesEqual(
  a: RenderViewState,
  b: RenderViewState,
): boolean {
  return (
    a.edgeLodLimit === b.edgeLodLimit &&
    a.includeAllLabels === b.includeAllLabels &&
    a.localEdgeDetailEnabled === b.localEdgeDetailEnabled
  );
}

export function viewportBoundsEqual(
  a: ViewportBounds | null,
  b: ViewportBounds | null,
): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return (
    a.minX === b.minX &&
    a.minY === b.minY &&
    a.maxX === b.maxX &&
    a.maxY === b.maxY
  );
}
