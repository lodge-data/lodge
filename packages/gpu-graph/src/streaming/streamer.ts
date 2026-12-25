/**
 * Viewport streaming: turn camera movement into a small number of window
 * requests, and never let a late response overwrite a newer view.
 *
 * Three rules, each of which was a real bug before it was a rule:
 *
 * 1. Requests are debounced until the camera rests, so a drag is one request.
 * 2. Viewports are snapped to tiles, so small pans reuse a cached window.
 * 3. Responses arrive out of order. Only the response for the tile the camera
 *    wants NOW is shown, and the cache never evicts that tile.
 */

import {
  VIEWPORT_REFETCH_DEBOUNCE_MS,
  type ViewportBounds,
} from "../bounds.ts";
import type { GraphWindow, GraphWindowSource } from "./source.ts";
import {
  applyViewportTileResponse,
  createViewportTileStore,
  projectionTileKey,
  quantizeProjectionTile,
  recordViewportTileRequest,
  VIEWPORT_TILE_CACHE_LIMIT,
} from "./tiles.ts";

export interface ViewportStreamerOptions {
  source: GraphWindowSource;
  maxNodes: number;
  maxEdges: number;
  /** Called with each window that matches the camera's current tile. */
  onWindow: (window: GraphWindow) => void;
  /** Called when a request fails for a reason other than being superseded. */
  onError: (error: unknown) => void;
  debounceMs?: number;
  cacheLimit?: number;
}

export interface ViewportStreamer {
  /** Report where the camera is. Cheap: call it on every view change. */
  update(bounds: ViewportBounds): void;
  /** Fetch the current tile now, skipping the debounce. */
  flush(): void;
  /** True when no camera move is waiting out the debounce and no request is
   *  in flight: what is shown is the window for where the camera rests.
   *  ``update`` and ``setBudget`` make it false synchronously, so a caller can
   *  poll it straight after moving the camera. */
  isIdle(): boolean;
  /** Change the budgets. Drops the cache, because cached windows were cut
   *  to the old budget, and refetches the camera's last tile. */
  setBudget(maxNodes: number, maxEdges: number): void;
  destroy(): void;
}

function isAbortError(error: unknown): boolean {
  return error instanceof DOMException && error.name === "AbortError";
}

export function createViewportStreamer(
  options: ViewportStreamerOptions,
): ViewportStreamer {
  const debounceMs = options.debounceMs ?? VIEWPORT_REFETCH_DEBOUNCE_MS;
  const cacheLimit = options.cacheLimit ?? VIEWPORT_TILE_CACHE_LIMIT;
  let store = createViewportTileStore<GraphWindow>();
  let maxNodes = options.maxNodes;
  let maxEdges = options.maxEdges;
  let last: ViewportBounds | null = null;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let inflight: AbortController | null = null;
  let shownKey: string | null = null;
  let destroyed = false;

  const request = (bounds: ViewportBounds) => {
    const tile = quantizeProjectionTile(bounds);
    const key = projectionTileKey(tile);
    recordViewportTileRequest(store, key);
    const cached = store.data.get(key);
    if (cached) {
      // A cached tile supersedes whatever is in flight: the camera came back.
      inflight?.abort();
      inflight = null;
      if (shownKey !== key) {
        shownKey = key;
        options.onWindow(cached);
      }
      return;
    }
    inflight?.abort();
    const controller = new AbortController();
    inflight = controller;
    const requestStore = store;
    options.source
      .fetchWindow({ bounds: tile, maxNodes, maxEdges, signal: controller.signal })
      .then((window) => {
        if (destroyed || requestStore !== store) return;
        applyViewportTileResponse(store, key, window, cacheLimit);
        if (store.latestKey !== key) return;
        if (inflight === controller) inflight = null;
        shownKey = key;
        options.onWindow(window);
      })
      .catch((error: unknown) => {
        if (destroyed || isAbortError(error)) return;
        options.onError(error);
      });
  };

  /** Run the debounced request now. A timer exists exactly when a camera
   *  move is waiting, and ``last`` is where that move ended. */
  const flush = () => {
    if (timer === null) return;
    clearTimeout(timer);
    timer = null;
    if (last && !destroyed) request(last);
  };

  return {
    update(bounds) {
      if (destroyed) return;
      last = bounds;
      if (timer !== null) clearTimeout(timer);
      timer = setTimeout(flush, debounceMs);
    },
    flush,
    isIdle() {
      return timer === null && inflight === null;
    },
    setBudget(nextNodes, nextEdges) {
      if (nextNodes === maxNodes && nextEdges === maxEdges) return;
      maxNodes = nextNodes;
      maxEdges = nextEdges;
      inflight?.abort();
      inflight = null;
      store = createViewportTileStore<GraphWindow>();
      shownKey = null;
      if (last && !destroyed) request(last);
    },
    destroy() {
      destroyed = true;
      if (timer !== null) clearTimeout(timer);
      inflight?.abort();
      store.data.clear();
    },
  };
}
