import { mapTheme, themedDocument } from "./geoCartography";
/**
 * A real picture of a configured ground style: the style rendered by MapLibre
 * itself, offscreen, at the operator's own camera.
 *
 * Nothing is faked. The same document the pane would draw, through the same
 * proxy with the same credentials, in a small map that is removed as soon as
 * it has idled once. Rendered one at a time so six thumbnails do not open six
 * WebGL contexts at once, and remembered for the page: a style does not
 * change while it is deployed, and the camera is bucketed so a nudge of the
 * map does not re-render every card.
 */

import { Map as MapLibreMap } from "maplibre-gl";
import "./maplibreWorker";

import type { GeoTheme } from "./geoBasemap";
import { fetchBasemapConfig } from "./geoBasemap";
import { withGeoBuildings } from "./geoBuildings";
import { basemapProjectPrefix } from "./geoMapOrigin";
import { geoTransformRequest } from "./geoMapRequest";
import {
  DEFAULT_PLACE_LABEL_STYLE,
  loadAuditedGeoStyle,
  prepareGeoStyle,
  styleBasemapLabels,
  type GeoStyleDocument,
} from "./geoMapStyle";

export interface ThumbnailCamera {
  longitude: number;
  latitude: number;
  zoom: number;
}

export const THUMBNAIL_WIDTH = 240;
export const THUMBNAIL_HEIGHT = 150;
/** Street level shows one block of one style; a continent shows nothing but
 *  colour. Between these the difference between styles is what is visible. */
const THUMBNAIL_MIN_ZOOM = 2;
const THUMBNAIL_MAX_ZOOM = 14;
const THUMBNAIL_TIMEOUT_MS = 20_000;

/** The camera the thumbnails share: the operator's, held to a scale where a
 *  style is legible and snapped so a small pan reuses the render. */
export function thumbnailCamera(camera: Partial<ThumbnailCamera> | null): ThumbnailCamera {
  // Persisted and command cameras arrive unvalidated; a NaN here would key
  // the cache on NaN and hand MapLibre a camera it never idles on.
  const finite = (value: unknown, fallback: number): number =>
    typeof value === "number" && Number.isFinite(value) ? value : fallback;
  const zoom = Math.round(
    Math.min(THUMBNAIL_MAX_ZOOM, Math.max(THUMBNAIL_MIN_ZOOM, finite(camera?.zoom, THUMBNAIL_MIN_ZOOM))),
  );
  // Eight degrees at zoom 0, halving per zoom level.
  const step = 2 ** (3 - zoom);
  const snap = (value: number) => Math.round(value / step) * step;
  return {
    longitude: snap(finite(camera?.longitude, -20)),
    latitude: snap(finite(camera?.latitude, 25)),
    zoom,
  };
}

export function thumbnailKey(
  projectId: string,
  style: string,
  theme: GeoTheme,
  camera: ThumbnailCamera,
): string {
  return `${projectId}|${style}|${theme}|${camera.longitude}|${camera.latitude}|${camera.zoom}`;
}

/** The document the pane would draw for this style, minus terrain: a
 *  thumbnail is flat, and elevation tiles would double its requests. */
export async function thumbnailStyle(
  projectId: string,
  style: string,
  theme: GeoTheme,
  signal?: AbortSignal,
): Promise<GeoStyleDocument | null> {
  const provider = mapTheme(style) ? theme : style;
  const config = await fetchBasemapConfig(projectId, provider, { signal });
  if (!config.source || !config.styleDocument) return null;
  const { document } = await loadAuditedGeoStyle(
    projectId,
    provider,
    config.source,
    config.styleDocument,
    { signal },
  );
  if (!document) return null;
  return prepareGeoStyle({
    style: withGeoBuildings(styleBasemapLabels(themedDocument(document, style), DEFAULT_PLACE_LABEL_STYLE), theme),
    terrain: null,
  });
}

/** Renders kept per page: a handful of cameras' worth. Each PNG is a few
 *  hundred kilobytes as a data URL, so the cache is bounded and evicts the
 *  oldest rather than growing with every opening at a new position. */
const CACHE_ENTRIES = 24;
const cache = new Map<string, Promise<string | null>>();
let queue: Promise<unknown> = Promise.resolve();

/**
 * A PNG data URL of the style at the camera, or null when it cannot be drawn;
 * the card then shows the style by name only. Deliberately not abortable: a
 * render one opening of the dialog started is the render the next opening
 * wants, and the dialog simply ignores answers that arrive after it closed.
 */
export function renderStyleThumbnail(
  projectId: string,
  style: string,
  theme: GeoTheme,
  camera: ThumbnailCamera,
): Promise<string | null> {
  const key = thumbnailKey(projectId, style, theme, camera);
  const cached = cache.get(key);
  if (cached) return cached;
  const remembered = queue
    .then(async () => {
      const document = await thumbnailStyle(projectId, style, theme);
      if (!document) return null;
      return paint(document, projectId, camera);
    })
    .catch(() => null);
  queue = remembered;
  cache.set(key, remembered);
  while (cache.size > CACHE_ENTRIES) {
    const oldest = cache.keys().next().value;
    if (oldest === undefined) break;
    cache.delete(oldest);
  }
  // A render that produced nothing is not remembered: the next opening may
  // have the tiles the budget refused this time.
  void remembered.then((url) => {
    if (url === null) cache.delete(key);
  });
  return remembered;
}

function paint(
  document: GeoStyleDocument,
  projectId: string,
  camera: ThumbnailCamera,
): Promise<string | null> {
  const container = window.document.createElement("div");
  container.style.cssText = `position:fixed;left:-10000px;top:0;width:${THUMBNAIL_WIDTH}px;height:${THUMBNAIL_HEIGHT}px;`;
  window.document.body.appendChild(container);
  const prefix = basemapProjectPrefix(projectId);
  return new Promise<string | null>((resolve) => {
    let map: MapLibreMap | null = null;
    let done = false;
    // Once, whatever fires second: a second ``remove`` throws inside MapLibre
    // and an unresolved promise here would hold every later thumbnail behind
    // it in the queue.
    const finish = (url: string | null) => {
      if (done) return;
      done = true;
      window.clearTimeout(timer);
      try {
        map?.remove();
      } catch {
        // The context is going away either way.
      }
      container.remove();
      resolve(url);
    };
    const timer = window.setTimeout(() => finish(null), THUMBNAIL_TIMEOUT_MS);
    try {
      map = new MapLibreMap({
        container,
        style: document as never,
        center: [camera.longitude, camera.latitude],
        zoom: camera.zoom,
        interactive: false,
        attributionControl: false,
        maplibreLogo: false,
        transformRequest: (url: string) => geoTransformRequest(url, prefix),
        // Read back once it has drawn: the buffer is otherwise cleared.
        canvasContextAttributes: { preserveDrawingBuffer: true, antialias: false },
        pixelRatio: 1,
        refreshExpiredTiles: false,
        fadeDuration: 0,
      });
    } catch {
      finish(null);
      return;
    }
    // Only ``idle`` decides. MapLibre also emits ``error`` for every refused
    // tile or glyph range, which is routine at the edge of coverage and would
    // otherwise throw away a render that is nearly complete.
    map.once("idle", () => {
      try {
        finish(map?.getCanvas().toDataURL("image/png") ?? null);
      } catch {
        finish(null);
      }
    });
  });
}
