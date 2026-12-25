import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import {
  fetchAssetCitations,
  fetchCitationEdgeTypes,
  postCitation,
  type CitationCreate,
  type CitationCreated,
} from "../src/modules/lineage/api";

/** Hand-rolled fetch mock that records the URL + init it was called
 * with, so we can assert the citation API client encodes the body
 * and route the way the backend expects. */
function mockFetch(body: unknown) {
  const fn = vi.fn(async () => {
    return new Response(JSON.stringify(body), {
      status: 200,
      headers: { "Content-Type": "application/json" },
    });
  });
  vi.stubGlobal("fetch", fn);
  return fn;
}

beforeEach(() => {
  vi.unstubAllGlobals();
});

afterEach(() => {
  vi.unstubAllGlobals();
});

describe("postCitation", () => {
  const fakeEdge: CitationCreated = {
    id: "edge-id",
    upstream_kind: "document",
    upstream_id: "cited-uuid",
    downstream_kind: "document",
    downstream_id: "citing-uuid",
    edge_type: "cites",
    edge_metadata: null,
    locator: null,
    emitter_kind: "user_direct",
    created_by: "user-uuid",
    created_at: "2026-05-12T00:00:00Z",
  };

  it("POSTs to /api/citations with JSON-encoded body", async () => {
    const fetchSpy = mockFetch(fakeEdge);
    const body: CitationCreate = {
      citing_asset: { kind: "document", id: "citing-uuid" },
      cited_asset: { kind: "document", id: "cited-uuid" },
      edge_type: "cites",
    };

    const result = await postCitation(body);

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/citations");
    expect(init.method).toBe("POST");
    const headers = new Headers(init.headers);
    expect(headers.get("Content-Type")).toBe("application/json");
    expect(JSON.parse(init.body as string)).toEqual(body);
    expect(result).toEqual(fakeEdge);
  });

  it("forwards optional locator fields in the request body", async () => {
    const fetchSpy = mockFetch(fakeEdge);
    const body: CitationCreate = {
      citing_asset: { kind: "transform", id: "transform" },
      cited_asset: { kind: "document", id: "doc" },
      edge_type: "quotes_from",
      citing_locator: { cell_index: 5 },
      cited_locator: { paragraph_id: 7 },
    };

    await postCitation(body);

    const [, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    const parsed = JSON.parse(init.body as string);
    expect(parsed.citing_locator).toEqual({ cell_index: 5 });
    expect(parsed.cited_locator).toEqual({ paragraph_id: 7 });
  });

  it("throws when the backend returns a non-2xx response", async () => {
    vi.stubGlobal(
      "fetch",
      vi.fn(
        async () =>
          new Response(
            JSON.stringify({ detail: "Self-citation is not allowed" }),
            {
              status: 400,
              headers: { "Content-Type": "application/json" },
            },
          ),
      ),
    );

    await expect(
      postCitation({
        citing_asset: { kind: "document", id: "x" },
        cited_asset: { kind: "document", id: "x" },
        edge_type: "cites",
      }),
    ).rejects.toThrow();
  });
});

describe("fetchAssetCitations with PR 45 filter options", () => {
  it("omits query params when opts is empty (back-compat with PR 0 baseline)", async () => {
    const fetchSpy = mockFetch({
      asset_kind: "document",
      asset_id: "x",
      citations: [],
    });

    await fetchAssetCitations("document", "x");

    const [url] = fetchSpy.mock.calls[0] as [string];
    expect(url).toContain("/assets/document/x/citations");
    expect(url).not.toContain("?");
  });

  it("encodes direction + emitterKind into the query string (user citations made FROM asset)", async () => {
    const fetchSpy = mockFetch({
      asset_kind: "document",
      asset_id: "x",
      citations: [],
    });

    // PR 45 panel filter: ``direction=incoming`` selects rows where
    // this asset is the citer (downstream in the edge model);
    // ``emitter_kind=user_direct`` scopes to user-authored rows.
    await fetchAssetCitations("document", "x", {
      direction: "incoming",
      emitterKind: "user_direct",
    });

    const [url] = fetchSpy.mock.calls[0] as [string];
    expect(url).toContain("direction=incoming");
    expect(url).toContain("emitter_kind=user_direct");
  });

  it("supports direction filter without emitterKind", async () => {
    const fetchSpy = mockFetch({
      asset_kind: "document",
      asset_id: "x",
      citations: [],
    });

    await fetchAssetCitations("document", "x", { direction: "outgoing" });

    const [url] = fetchSpy.mock.calls[0] as [string];
    expect(url).toContain("direction=outgoing");
    expect(url).not.toContain("emitter_kind");
  });
});

describe("fetchCitationEdgeTypes", () => {
  it("returns the edge_types array from the response", async () => {
    mockFetch({ edge_types: ["cites", "quotes_from", "evidence_for"] });

    const result = await fetchCitationEdgeTypes();

    expect(result).toEqual(["cites", "quotes_from", "evidence_for"]);
  });

  it("GETs /citations/edge-types", async () => {
    const fetchSpy = mockFetch({ edge_types: [] });

    await fetchCitationEdgeTypes();

    const [url] = fetchSpy.mock.calls[0] as [string];
    expect(url).toContain("/citations/edge-types");
  });
});
