/**
 * Viewport tiles: how a streamed graph decides what to ask for and what to keep.
 *
 * The camera moves continuously and a data source should not be asked for a
 * new window on every frame of a pan. A viewport is therefore snapped to a
 * tile: a box larger than the screen whose center sits on a coarse grid. Small
 * pans stay inside the same tile, so they produce the same key and hit the
 * cache instead of the network.
 */

import type { ViewportBounds } from "../bounds.ts";

export const VIEWPORT_TILE_CACHE_LIMIT = 4;

/** How much larger than the viewport a tile is. Absorbs pans across a force
 *  layout, where nodes are spread evenly, without refetching. */
export const VIEWPORT_TILE_SCALE = 2.1;

/** A tile never collapses to a point. One layout unit is a sensible floor. */
export const VIEWPORT_TILE_MIN_SPAN = 1;

/**
 * Snap a viewport to its tile: ``VIEWPORT_TILE_SCALE`` times larger, centered
 * on a grid with a pitch of a third of the tile, so a pan smaller than that
 * pitch maps to the same tile.
 */
export function quantizeProjectionTile(bounds: ViewportBounds): ViewportBounds {
  const width = Math.max(bounds.maxX - bounds.minX, VIEWPORT_TILE_MIN_SPAN);
  const height = Math.max(bounds.maxY - bounds.minY, VIEWPORT_TILE_MIN_SPAN);
  const tileWidth = width * VIEWPORT_TILE_SCALE;
  const tileHeight = height * VIEWPORT_TILE_SCALE;
  const stepX = tileWidth / 3;
  const stepY = tileHeight / 3;
  const centerX = (bounds.minX + bounds.maxX) / 2;
  const centerY = (bounds.minY + bounds.maxY) / 2;
  const snappedCenterX = Math.round(centerX / stepX) * stepX;
  const snappedCenterY = Math.round(centerY / stepY) * stepY;
  return {
    minX: snappedCenterX - tileWidth / 2,
    minY: snappedCenterY - tileHeight / 2,
    maxX: snappedCenterX + tileWidth / 2,
    maxY: snappedCenterY + tileHeight / 2,
  };
}

/** A stable cache key for a projection tile. Two decimals is far below any
 *  tile pitch, so distinct tiles never collide. */
export function projectionTileKey(tile: ViewportBounds): string {
  return [tile.minX, tile.minY, tile.maxX, tile.maxY]
    .map((value) => value.toFixed(2))
    .join("|");
}

/**
 * The bookkeeping a streamed viewport needs, in one place.
 *
 * Two things happen at different times and the ORDER between them is the whole
 * bug: the tile the camera wants is recorded when a request goes out, and the
 * cache is trimmed when a response comes back. Responses do not arrive in the
 * order they were asked for, so trimming has to consult what the camera wants
 * NOW rather than what it wanted when this particular response was requested.
 * Keeping both in one object makes that relationship testable without a React
 * renderer.
 */
export interface ViewportTileStore<T> {
  data: Map<string, T>;
  /** Last tile REQUESTED. The nearest thing to "what the camera wants" that
   *  is known at response time, and deliberately not "what is on screen": a
   *  camera resting on an already-cached tile issues no new request. */
  latestKey: string | null;
}

export function createViewportTileStore<T>(): ViewportTileStore<T> {
  return { data: new Map(), latestKey: null };
}

/** Called as a request goes out, before any await. */
export function recordViewportTileRequest<T>(
  store: ViewportTileStore<T>,
  key: string,
): void {
  store.latestKey = key;
}

/** Called as a response lands. Trims without discarding what is on screen. */
export function applyViewportTileResponse<T>(
  store: ViewportTileStore<T>,
  key: string,
  value: T,
  limit: number = VIEWPORT_TILE_CACHE_LIMIT,
): void {
  store.data.set(key, value);
  evictViewportTiles(store.data, { protectedKey: store.latestKey, limit });
}

/**
 * Trim the viewport tile cache, never discarding the tile the camera is on.
 *
 * Insertion order is the wrong policy on its own because responses do not
 * arrive in the order they were requested. A fast zoom out asks for several
 * intermediate tiles on the way, and the destination tile can come back FIRST
 * when it is a server cache hit while the intermediate ones are still being
 * built. Evicting oldest-first then throws away exactly the tile being looked
 * at, in favour of viewports the user has already left: the view shows the
 * full extent, loses it, and fetches it again because the cache no longer has
 * it. A flicker, and a second build of the most expensive window there is.
 *
 * Mutates in place: the caller holds this map in a ref across renders.
 */
export function evictViewportTiles<T>(
  cache: Map<string, T>,
  options: { protectedKey?: string | null; limit?: number } = {},
): void {
  const limit = options.limit ?? VIEWPORT_TILE_CACHE_LIMIT;
  const protectedKey = options.protectedKey ?? null;
  while (cache.size > limit) {
    let victim: string | undefined;
    for (const key of cache.keys()) {
      if (key !== protectedKey) {
        victim = key;
        break;
      }
    }
    // Only the protected tile is left, so the cache is already as small as it
    // can be without discarding what is on screen.
    if (victim === undefined) return;
    cache.delete(victim);
  }
}
