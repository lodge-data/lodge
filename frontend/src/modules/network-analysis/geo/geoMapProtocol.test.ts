import { afterEach, describe, expect, it, vi } from "vitest";

import {
  decodeEmbeddedBasemapUrl,
  embeddedBasemapUrl,
  fetchEmbeddedBasemapResource,
} from "./geoMapProtocol";

const ORIGIN = "https://lodge.example";
const TILE = `${ORIGIN}/api/network/basemap/project-1/terrain/source/6/15/26.png`;

afterEach(() => {
  vi.unstubAllGlobals();
  delete (
    globalThis as typeof globalThis & { __LODGE_EMBED_HOST_ORIGIN__?: string }
  ).__LODGE_EMBED_HOST_ORIGIN__;
});

describe("embedded basemap protocol", () => {
  it("round-trips a basemap resource URL", () => {
    expect(decodeEmbeddedBasemapUrl(embeddedBasemapUrl(TILE))).toBe(TILE);
  });

  it("loads bytes through the embedded main-frame fetch bridge", async () => {
    (
      globalThis as typeof globalThis & {
        __LODGE_EMBED_HOST_ORIGIN__?: string;
      }
    ).__LODGE_EMBED_HOST_ORIGIN__ = ORIGIN;
    const bytes = new Uint8Array([1, 2, 3]);
    const fetch = vi.fn().mockResolvedValue(
      new Response(bytes, {
        status: 200,
        headers: { "Cache-Control": "public, max-age=60", ETag: '"tile"' },
      }),
    );
    vi.stubGlobal("fetch", fetch);

    const response = await fetchEmbeddedBasemapResource(
      {
        url: embeddedBasemapUrl(TILE),
        type: "image",
        headers: { "X-Lodge-Project-Id": "project-1" },
      },
      new AbortController(),
      "project-1",
    );

    expect(fetch).toHaveBeenCalledWith(
      TILE,
      expect.objectContaining({
        headers: { "X-Lodge-Project-Id": "project-1" },
      }),
    );
    expect(new Uint8Array(response.data as ArrayBuffer)).toEqual(bytes);
    expect(response.cacheControl).toBe("public, max-age=60");
    expect(response.etag).toBe('"tile"');
  });

  it("carries an overlay tile of the same project through the bridge", async () => {
    (
      globalThis as typeof globalThis & {
        __LODGE_EMBED_HOST_ORIGIN__?: string;
      }
    ).__LODGE_EMBED_HOST_ORIGIN__ = ORIGIN;
    const fetch = vi.fn().mockResolvedValue(new Response(new Uint8Array([9]), { status: 200 }));
    vi.stubGlobal("fetch", fetch);
    await fetchEmbeddedBasemapResource(
      {
        url: embeddedBasemapUrl(
          `${ORIGIN}/api/network/geo/overlays/project-1/radar/abc123/4/3/6.png`,
        ),
        type: "arrayBuffer",
      },
      new AbortController(),
      "project-1",
    );
    expect(fetch).toHaveBeenCalledTimes(1);
    await expect(
      fetchEmbeddedBasemapResource(
        {
          url: embeddedBasemapUrl(
            `${ORIGIN}/api/network/geo/overlays/project-2/radar/abc123/4/3/6.png`,
          ),
          type: "arrayBuffer",
        },
        new AbortController(),
        "project-1",
      ),
    ).rejects.toThrow("rejected an unsupported URL");
  });

  it("rejects a non-basemap API URL", async () => {
    (
      globalThis as typeof globalThis & {
        __LODGE_EMBED_HOST_ORIGIN__?: string;
      }
    ).__LODGE_EMBED_HOST_ORIGIN__ = ORIGIN;
    vi.stubGlobal("fetch", vi.fn());

    await expect(
      fetchEmbeddedBasemapResource(
        {
          url: embeddedBasemapUrl(`${ORIGIN}/api/auth/me`),
          type: "json",
        },
        new AbortController(),
        "project-1",
      ),
    ).rejects.toThrow("rejected an unsupported URL");
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });

  it("preserves HTTP status and the original URL for map error handling", async () => {
    (
      globalThis as typeof globalThis & {
        __LODGE_EMBED_HOST_ORIGIN__?: string;
      }
    ).__LODGE_EMBED_HOST_ORIGIN__ = ORIGIN;
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue(
        new Response(null, { status: 401, statusText: "Unauthorized" }),
      ),
    );

    await expect(
      fetchEmbeddedBasemapResource(
        { url: embeddedBasemapUrl(TILE), type: "arrayBuffer" },
        new AbortController(),
        "project-1",
      ),
    ).rejects.toMatchObject({ status: 401, url: TILE });
  });

  it("rejects another project's basemap path", async () => {
    (
      globalThis as typeof globalThis & {
        __LODGE_EMBED_HOST_ORIGIN__?: string;
      }
    ).__LODGE_EMBED_HOST_ORIGIN__ = ORIGIN;
    vi.stubGlobal("fetch", vi.fn());

    await expect(
      fetchEmbeddedBasemapResource(
        { url: embeddedBasemapUrl(TILE), type: "arrayBuffer" },
        new AbortController(),
        "project-2",
      ),
    ).rejects.toThrow("rejected an unsupported URL");
    expect(globalThis.fetch).not.toHaveBeenCalled();
  });
});
