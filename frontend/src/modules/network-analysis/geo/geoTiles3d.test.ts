/**
 * The pure logic behind the self-hosted 3D model layer.
 *
 * Two of these tests are the client half of an invariant the server owns and
 * are worth more than they look: the load options must carry the fetch
 * credentials at the TOP level and the tileset guardrails under ``tileset``,
 * because ``Tile3DLayer`` reads them from exactly those two places and
 * silently ignores anything else. A guardrail set in the wrong place reads as
 * configured in review and does nothing at runtime.
 *
 * The picking tests pin the honest fallback. deck.gl cannot resolve a b3dm
 * feature -- see the module docstring -- so a pick resolves only when the tile
 * carries one distinct key, and every other case is reported rather than
 * silently selecting the wrong facility.
 */

import { describe, expect, it, vi } from "vitest";

import {
  createTiles3dLayer,
  probeTiles3dRoot,
  tiles3dBaseUrl,
  tiles3dLayerId,
  tiles3dLoadOptions,
  tiles3dPickedKey,
  tiles3dRootUrl,
  tiles3dUnavailableMessage,
  tiles3dUnavailableReason,
  TILES3D_MAX_MEMORY_MB,
  TILES3D_MAX_REQUESTS,
  TILES3D_MAX_SCREEN_SPACE_ERROR,
  type Tiles3DPickedTile,
} from "./geoTiles3d";

const PROJECT = "11111111-1111-1111-1111-111111111111";
const SOURCE = "0123456789abcdef";

describe("tiles3dBaseUrl", () => {
  it("addresses the proxy for a valid set and token", () => {
    expect(tiles3dBaseUrl(PROJECT, "buildings", SOURCE)).toContain(
      `/network/tiles3d/${PROJECT}/buildings/${SOURCE}`,
    );
  });

  it.each(["Buildings", "-bad", "a".repeat(33), "with space", ""])(
    "refuses the set id %s",
    (set) => {
      expect(() => tiles3dBaseUrl(PROJECT, set, SOURCE)).toThrow();
    },
  );

  it.each(["not-hex", "0123456789ABCDEF", "0123", ""])(
    "refuses the source token %s",
    (source) => {
      expect(() => tiles3dBaseUrl(PROJECT, "buildings", source)).toThrow();
    },
  );
});

describe("tiles3dRootUrl", () => {
  it("routes the root through the tileset route", () => {
    expect(tiles3dRootUrl(PROJECT, "buildings", SOURCE, "tileset.json")).toContain(
      "/tileset/tileset.json",
    );
  });

  it("encodes each segment without eating the separators", () => {
    const url = tiles3dRootUrl(PROJECT, "buildings", SOURCE, "north side/tileset.json");
    expect(url).toContain("/tileset/north%20side/tileset.json");
  });

  it("encodes a segment that would otherwise open a query", () => {
    // The remainder comes from the server, but it is being pasted into a URL
    // here, and a raw ``?`` would turn the rest of the path into a query the
    // proxy would never see as a path.
    const url = tiles3dRootUrl(PROJECT, "buildings", SOURCE, "a?b/tileset.json");
    expect(url).not.toContain("?b");
    expect(url).toContain("a%3Fb");
  });
});

describe("tiles3dUnavailableReason", () => {
  it.each([
    [409, "not_configured"],
    [403, "not_permitted"],
    [401, "not_permitted"],
    [404, "unreachable"],
    [422, "unreachable"],
  ])("maps %i onto %s", (status, reason) => {
    expect(tiles3dUnavailableReason(status)).toBe(reason);
  });

  it.each([200, 429, 500, 502, 410])(
    "leaves the set alone for %i",
    (status) => {
      // A transient refusal or a source change must never tear the buildings
      // down: the first will pass and the second is handled by reloading the
      // configuration.
      expect(tiles3dUnavailableReason(status)).toBeNull();
    },
  );
});

describe("tiles3dUnavailableMessage", () => {
  it("prefers the proxy's own sentence", () => {
    // Only the server knows WHICH variable is unset, and the generic sentence
    // would send an operator to a deployment that is configured.
    expect(
      tiles3dUnavailableMessage("not_configured", "set LODGE_TILES3D_ROOT_URL_CITY"),
    ).toBe("set LODGE_TILES3D_ROOT_URL_CITY");
  });

  it("falls back to the static message when there is none", () => {
    expect(tiles3dUnavailableMessage("not_permitted")).toContain(
      "egress allowlist",
    );
  });
});

describe("tiles3dLoadOptions", () => {
  it("puts the fetch options where every CHILD request reads them", () => {
    // ``Tileset3D`` passes ``loadOptions`` down to every tile's ``load()`` and
    // loaders.gl turns a fetch OBJECT into a bound ``fetchFile``. Top level is
    // the only place that reaches the children rather than only the root.
    const options = tiles3dLoadOptions();
    expect(options.fetch).toMatchObject({ credentials: "include" });
  });

  it("puts the perf guardrails under tileset, which is where the layer reads them", () => {
    // Set as layer props instead, every one of these is silently ignored and
    // the tileset runs on its own defaults: 32 MB, 64 requests, error 8.
    expect(tiles3dLoadOptions().tileset).toEqual({
      maximumMemoryUsage: TILES3D_MAX_MEMORY_MB,
      maximumScreenSpaceError: TILES3D_MAX_SCREEN_SPACE_ERROR,
      throttleRequests: true,
      maxRequests: TILES3D_MAX_REQUESTS,
    });
  });

  it("keeps maxRequests matched to the proxy's own concurrency ceiling", () => {
    // The proxy's TILES3D_MAX_CONCURRENT_FETCHES. Asking for more only moves
    // the wait into the server's queue, where deck.gl can no longer cancel a
    // request the camera has moved past.
    expect(TILES3D_MAX_REQUESTS).toBe(6);
  });
});

describe("createTiles3dLayer", () => {
  it("carries the source token in its id, so a set change replaces the layer", () => {
    const layer = createTiles3dLayer({
      projectId: PROJECT,
      set: "buildings",
      source: SOURCE,
      root: "tileset.json",
      theme: "dark",
    });
    expect(layer.id).toBe(tiles3dLayerId(SOURCE));
    expect(layer.props.data).toContain("/tileset/tileset.json");
  });

  it("is not pickable without a handler", () => {
    // An armed pick with nothing behind it would swallow every click meant for
    // the facilities underneath.
    const layer = createTiles3dLayer({
      projectId: PROJECT,
      set: "buildings",
      source: SOURCE,
      root: "tileset.json",
      theme: "dark",
    });
    expect(layer.props.pickable).toBe(false);
  });

  it("hands the picked TILE to the caller", () => {
    const onPickTile = vi.fn();
    const layer = createTiles3dLayer({
      projectId: PROJECT,
      set: "buildings",
      source: SOURCE,
      root: "tileset.json",
      theme: "dark",
      onPickTile,
    });
    expect(layer.props.pickable).toBe(true);
    const tile = { content: { batchTableJson: {} } };
    (layer.props.onClick as (info: { object?: unknown }) => void)({ object: tile });
    expect(onPickTile).toHaveBeenCalledWith(tile);
  });
});

describe("createTiles3dLayer depth and credits", () => {
  const build = (onCredit?: (copyright: unknown) => void) =>
    createTiles3dLayer({
      projectId: PROJECT,
      set: "buildings",
      source: SOURCE,
      root: "tileset.json",
      theme: "dark",
      onCredit,
    });

  it("depth-tests AND depth-writes, because a model is real geometry", () => {
    // Both halves matter and they fail differently. Without the test the model
    // draws over the buildings standing in front of it; without the write the
    // ground behind it draws over its own roofs. The pane's marks take the
    // opposite stance deliberately -- see ``geoDepth``.
    expect(build().props.parameters).toEqual({
      depthCompare: "less-equal",
      depthWriteEnabled: true,
    });
  });

  it("forwards a tileset's declared copyright", () => {
    const onCredit = vi.fn();
    const layer = build(onCredit);
    (layer.props.onTilesetLoad as (tileset: unknown) => void)({
      tileset: { asset: { copyright: "City of Madison;Survey Contractor" } },
    });
    expect(onCredit).toHaveBeenCalledWith("City of Madison;Survey Contractor");
  });

  it("forwards a nested tileset's copyright as its tiles arrive", () => {
    // A set stitched from several surveys can name an owner that only applies
    // once the camera reaches the ground that survey covers.
    const onCredit = vi.fn();
    const layer = build(onCredit);
    (layer.props.onTileLoad as (tile: unknown) => void)({
      content: { asset: { copyright: "Regional Import" } },
    });
    expect(onCredit).toHaveBeenCalledWith("Regional Import");
  });

  it("wires no credit callbacks when nobody is collecting", () => {
    // ``onTileLoad`` fires for every tile of a set. Armed with nothing behind
    // it, that is a callback per tile that exists to do nothing.
    const layer = build();
    expect(layer.props.onTilesetLoad).toBeUndefined();
    expect(layer.props.onTileLoad).toBeUndefined();
  });
});

describe("tiles3d performance guardrails", () => {
  it("holds a site rather than a mobile device's 32 MB", () => {
    // At the loader's default the pane evicts tiles that are still on screen
    // and refetches them on the next traversal, which under a pitched camera
    // is permanent churn: the far half of the frame is always the half being
    // thrown away. It is a ceiling evicted against, not an allocation, so a
    // small set never pays it.
    expect(TILES3D_MAX_MEMORY_MB).toBe(512);
  });

  it("tolerates coarser geometry than a mesh that IS the subject", () => {
    // The model is context under a network. Refining it to the loader's
    // default of 8 spends the bandwidth and the frame budget the graph on top
    // of it needs. A deployment whose set IS the subject would want this
    // lower, which is a deliberate trade rather than an oversight.
    expect(TILES3D_MAX_SCREEN_SPACE_ERROR).toBe(24);
  });
});

describe("tiles3dPickedKey", () => {
  const tile = (batchTableJson: Record<string, unknown> | null): Tiles3DPickedTile => ({
    content: { batchTableJson },
  });

  it("resolves a tile carrying one distinct key", () => {
    expect(tiles3dPickedKey(tile({ lodge_site: ["SITE-1"] }), "lodge_site")).toEqual({
      status: "resolved",
      key: "SITE-1",
    });
  });

  it("resolves when one key repeats across a tile's features", () => {
    // Several batch rows for one building is still one building.
    expect(
      tiles3dPickedKey(tile({ lodge_site: ["SITE-1", "SITE-1"] }), "lodge_site"),
    ).toEqual({ status: "resolved", key: "SITE-1" });
  });

  it("accepts a numeric key", () => {
    expect(tiles3dPickedKey(tile({ lodge_site: [42] }), "lodge_site")).toEqual({
      status: "resolved",
      key: "42",
    });
  });

  it("refuses a tile batching several distinct keys", () => {
    // The whole reason the linking is per tile: deck.gl cannot say WHICH
    // feature of a b3dm was picked, so a tile with two keys cannot answer, and
    // answering with the first would select a different facility from the one
    // the operator clicked.
    expect(
      tiles3dPickedKey(tile({ lodge_site: ["SITE-1", "SITE-2"] }), "lodge_site"),
    ).toEqual({ status: "ambiguous", distinct: 2 });
  });

  it("reports a set converted without a batch table", () => {
    expect(tiles3dPickedKey(tile(null), "lodge_site")).toEqual({
      status: "no_batch_table",
    });
    expect(tiles3dPickedKey(undefined, "lodge_site")).toEqual({
      status: "no_batch_table",
    });
  });

  it("reports a declaration naming a property the tile does not carry", () => {
    expect(tiles3dPickedKey(tile({ other: ["x"] }), "lodge_site")).toEqual({
      status: "key_absent",
    });
  });

  it("treats a column of blanks as no key at all", () => {
    expect(
      tiles3dPickedKey(tile({ lodge_site: ["", "   ", null] }), "lodge_site"),
    ).toEqual({ status: "key_absent" });
  });
});

describe("probeTiles3dRoot", () => {
  const probe = (init: Partial<Response> & { status: number }) =>
    probeTiles3dRoot(PROJECT, "buildings", SOURCE, "tileset.json", {
      fetchImpl: vi.fn().mockResolvedValue(init) as unknown as typeof fetch,
    });

  it("says nothing is wrong when the root is served", async () => {
    await expect(probe({ ok: true, status: 200 })).resolves.toBeNull();
  });

  it("reports a set the deployment does not configure", async () => {
    await expect(probe({ ok: false, status: 409 })).resolves.toBe("not_configured");
  });

  it("reports a host the project never allowed", async () => {
    await expect(probe({ ok: false, status: 403 })).resolves.toBe("not_permitted");
  });

  it("distinguishes a changed source from a dead set", async () => {
    // The pane reloads its configuration for this one rather than telling the
    // operator anything.
    await expect(probe({ ok: false, status: 410 })).resolves.toBe("source_changed");
  });

  it("does not report a transient failure as a dead set", async () => {
    await expect(probe({ ok: false, status: 503 })).resolves.toBeNull();
  });

  it("does not report an aborted probe as a dead set", async () => {
    const outcome = await probeTiles3dRoot(
      PROJECT,
      "buildings",
      SOURCE,
      "tileset.json",
      {
        fetchImpl: vi
          .fn()
          .mockRejectedValue(new DOMException("aborted", "AbortError")) as unknown as typeof fetch,
      },
    );
    expect(outcome).toBeNull();
  });
});
