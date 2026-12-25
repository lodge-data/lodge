export const DEFAULT_WHEEL_PIXELS_PER_DOUBLE = 80;

const LINE_DELTA_PIXEL_FACTOR = 16;
const PAGE_DELTA_PIXEL_FACTOR = 100;

export interface WheelLike {
  deltaY: number;
  deltaMode: number;
}

export interface OrthographicZoomState {
  target: [number, number, number];
  zoom: number;
}

export interface ScreenPoint {
  x: number;
  y: number;
}

export interface ViewportSize {
  width: number;
  height: number;
}

export function wheelDeltaPixels(event: WheelLike): number {
  const factor =
    event.deltaMode === 0
      ? 1
      : event.deltaMode === 1
        ? LINE_DELTA_PIXEL_FACTOR
        : PAGE_DELTA_PIXEL_FACTOR;
  return event.deltaY * factor;
}

export function wheelZoomScale(
  event: WheelLike,
  pixelsPerDouble = DEFAULT_WHEEL_PIXELS_PER_DOUBLE,
): number {
  const safePixelsPerDouble = Math.max(1, pixelsPerDouble);
  return Math.pow(2, wheelDeltaPixels(event) / safePixelsPerDouble);
}

export function zoomOrthographicViewAtScreenPoint({
  viewState,
  screenPoint,
  viewport,
  scale,
  minZoom = Number.NEGATIVE_INFINITY,
  maxZoom = Number.POSITIVE_INFINITY,
}: {
  viewState: OrthographicZoomState;
  screenPoint: ScreenPoint;
  viewport: ViewportSize;
  scale: number;
  minZoom?: number;
  maxZoom?: number;
}): OrthographicZoomState {
  if (!Number.isFinite(scale) || scale <= 0) return viewState;

  const currentZoom = Number.isFinite(viewState.zoom) ? viewState.zoom : 0;
  const nextZoom = clamp(currentZoom - Math.log2(scale), minZoom, maxZoom);
  if (nextZoom === currentZoom) return viewState;

  const currentScale = Math.pow(2, currentZoom);
  const nextScale = Math.pow(2, nextZoom);
  const offsetX = screenPoint.x - viewport.width / 2;
  const offsetY = screenPoint.y - viewport.height / 2;
  const worldX = viewState.target[0] + offsetX / currentScale;
  const worldY = viewState.target[1] + offsetY / currentScale;

  return {
    target: [
      worldX - offsetX / nextScale,
      worldY - offsetY / nextScale,
      viewState.target[2],
    ],
    zoom: nextZoom,
  };
}

function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}
