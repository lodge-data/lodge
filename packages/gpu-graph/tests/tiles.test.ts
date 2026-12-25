import { describe, expect, it } from "vitest";

import {
  VIEWPORT_TILE_CACHE_LIMIT,
  applyViewportTileResponse,
  createViewportTileStore,
  evictViewportTiles,
  recordViewportTileRequest,
} from "../src/streaming/tiles.ts";

/**
 * The cache trims to a bounded size, and which tile it drops is the whole
 * question. Responses do not arrive in the order they were requested: a fast
 * zoom out asks for the intermediate viewports it passes through as well as
 * the destination, and the destination can come back FIRST when it is a server
 * cache hit while the intermediate ones are still being built.
 *
 * Evicting oldest-inserted then discards exactly the tile on screen. What the
 * user sees is the whole extent appear, disappear back to the zoomed-in
 * subset, and reappear seconds later once it has been fetched a second time --
 * a flicker plus a duplicated build of the most expensive window there is.
 */

function cacheOf(...keys: string[]): Map<string, string> {
  return new Map(keys.map((key) => [key, `data:${key}`]));
}

describe("evictViewportTiles", () => {
  it("never drops the tile the camera is on, however early it arrived", () => {
    // The destination of a zoom out came back first, then four intermediate
    // viewports finished behind it.
    const cache = cacheOf(
      "wide",
      "mid-1",
      "mid-2",
      "mid-3",
      "mid-4",
      "mid-5",
    );

    evictViewportTiles(cache, { protectedKey: "wide", limit: 4 });

    expect(cache.size).toBe(4);
    expect(cache.has("wide")).toBe(true);
    // Oldest of the rest went first: the policy is still recency, with one
    // exception rather than a different rule.
    expect([...cache.keys()]).toEqual(["wide", "mid-3", "mid-4", "mid-5"]);
  });

  it("evicts oldest-first when the protected tile is not in the cache", () => {
    const cache = cacheOf("a", "b", "c", "d", "e");

    evictViewportTiles(cache, { protectedKey: "not-present", limit: 4 });

    expect([...cache.keys()]).toEqual(["b", "c", "d", "e"]);
  });

  it("evicts oldest-first when nothing is protected", () => {
    const cache = cacheOf("a", "b", "c", "d", "e");

    evictViewportTiles(cache, { limit: 4 });

    expect([...cache.keys()]).toEqual(["b", "c", "d", "e"]);
  });

  it("keeps the protected tile even when it is the only thing left", () => {
    // A limit of zero would otherwise loop forever looking for a victim it is
    // not allowed to take.
    const cache = cacheOf("wide");

    evictViewportTiles(cache, { protectedKey: "wide", limit: 0 });

    expect([...cache.keys()]).toEqual(["wide"]);
  });

  it("does nothing when the cache is already within its limit", () => {
    const cache = cacheOf("a", "b");

    evictViewportTiles(cache, { protectedKey: "a", limit: 4 });

    expect([...cache.keys()]).toEqual(["a", "b"]);
  });

  it("defaults to the module's cache limit", () => {
    const keys = Array.from(
      { length: VIEWPORT_TILE_CACHE_LIMIT + 3 },
      (_value, index) => `tile-${index}`,
    );
    const cache = cacheOf(...keys);

    evictViewportTiles(cache, { protectedKey: keys[0] });

    expect(cache.size).toBe(VIEWPORT_TILE_CACHE_LIMIT);
    expect(cache.has(keys[0])).toBe(true);
  });

  it("survives the gesture that produced the bug", () => {
    // Zoom out through four levels, destination first, then the intermediate
    // viewports settle one at a time. The destination must be present after
    // every single arrival, not merely at the end, because the view
    // re-renders from this cache on each one.
    const cache = new Map<string, string>();
    const destination = "z8-wide";
    cache.set(destination, "data");

    for (const intermediate of ["z11", "z10", "z9", "z8b", "z8c"]) {
      cache.set(intermediate, "data");
      evictViewportTiles(cache, { protectedKey: destination, limit: 4 });
      expect(cache.has(destination)).toBe(true);
    }
  });
});

describe("viewport tile store: request order vs response order", () => {
  it("keeps the destination tile when it answers before the tiles asked for after it", () => {
    // The gesture: a fast zoom out. The camera passes through three viewports
    // on the way and settles on a fourth. Requests go out in pass order, but
    // the DESTINATION answers first because it is a server cache hit while the
    // intermediate windows are still being built.
    const store = createViewportTileStore<string>();

    recordViewportTileRequest(store, "z11-start");
    recordViewportTileRequest(store, "z10");
    recordViewportTileRequest(store, "z9");
    recordViewportTileRequest(store, "z8-destination");

    applyViewportTileResponse(store, "z8-destination", "wide", 4);
    expect(store.data.has("z8-destination")).toBe(true);

    // Now the superseded viewports finish, one at a time. After every single
    // one the view re-renders from this store, so the destination has to
    // survive each arrival, not merely be present at the end.
    for (const late of ["z11-start", "z10", "z9"]) {
      applyViewportTileResponse(store, late, "narrow", 4);
      expect(store.data.has("z8-destination")).toBe(true);
    }

    expect(store.data.size).toBe(4);
  });

  it("protects the tile the camera moved to, not the one that just answered", () => {
    // The distinction the wiring has to get right: ``latestKey`` is recorded
    // when a request goes OUT, so a response for a viewport already left does
    // not promote itself.
    const store = createViewportTileStore<string>();
    recordViewportTileRequest(store, "current");
    applyViewportTileResponse(store, "current", "data", 2);

    // Camera has not moved; two stale responses land.
    applyViewportTileResponse(store, "stale-a", "data", 2);
    applyViewportTileResponse(store, "stale-b", "data", 2);

    expect(store.data.has("current")).toBe(true);
    expect(store.data.size).toBe(2);
  });

  it("releases the old tile once the camera actually moves on", () => {
    // Protection follows the camera. Otherwise the first tile of a session
    // would be pinned forever and the budget would be one smaller than it says.
    const store = createViewportTileStore<string>();
    recordViewportTileRequest(store, "first");
    applyViewportTileResponse(store, "first", "data", 2);

    recordViewportTileRequest(store, "second");
    applyViewportTileResponse(store, "second", "data", 2);
    applyViewportTileResponse(store, "third", "data", 2);

    expect(store.data.has("second")).toBe(true);
    expect(store.data.has("first")).toBe(false);
  });

  it("re-protects a tile the camera returns to, even though no fetch is issued", () => {
    // The wiring decision this fix rests on: the request is RECORDED before
    // the caller's "already cached, nothing to fetch" early return. A camera
    // that comes back to a cached tile issues no request and never re-inserts
    // it, so its position in the map stays old. Protection is the only thing
    // keeping it. Move the record below that guard and this is the case that
    // silently breaks while every other test still passes.
    const store = createViewportTileStore<string>();
    for (const key of ["a", "b", "c", "d"]) {
      recordViewportTileRequest(store, key);
      applyViewportTileResponse(store, key, "data", 4);
    }
    // Camera returns to the oldest tile. Already cached: no response arrives.
    recordViewportTileRequest(store, "a");

    // A neighbouring tile then loads and pushes the cache over its limit.
    applyViewportTileResponse(store, "e", "data", 4);

    expect(store.data.has("a")).toBe(true);
    expect(store.data.has("b")).toBe(false);
  });

  it("keeps protecting through a cache clear", () => {
    // A clear can land between a request and its response. Resetting the
    // protected key there would put the in-flight wide tile back on plain
    // oldest-first eviction at exactly the wrong moment.
    const store = createViewportTileStore<string>();
    recordViewportTileRequest(store, "wide");
    store.data.clear();

    applyViewportTileResponse(store, "wide", "data", 2);
    applyViewportTileResponse(store, "other-1", "data", 2);
    applyViewportTileResponse(store, "other-2", "data", 2);

    expect(store.data.has("wide")).toBe(true);
  });
});
