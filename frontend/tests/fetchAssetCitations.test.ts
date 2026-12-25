import { afterEach, describe, expect, it, vi } from "vitest";

import { fetchAssetCitations } from "../src/modules/lineage/api";

const entityId = "00000000-0000-4000-8000-000000000001";

function mockFetch(payload: unknown) {
  const fetchMock = vi.fn().mockResolvedValue({
    ok: true,
    status: 200,
    json: async () => payload,
    text: async () => JSON.stringify(payload),
    headers: new Headers({ "content-type": "application/json" }),
  } as unknown as Response);
  vi.stubGlobal("fetch", fetchMock);
  return fetchMock;
}

describe("fetchAssetCitations", () => {
  afterEach(() => {
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("calls /assets/{kind}/{id}/citations and parses the response", async () => {
    const responseBody = {
      asset_kind: "entity",
      asset_id: entityId,
      citations: [
        {
          edge_id: "edge-1",
          direction: "incoming",
          other_kind: "document",
          other_id: "00000000-0000-4000-8000-000000000002",
          other_name: "Methodology section.pdf",
          accessible: true,
          edge_type: "quotes_from",
          locator: { paragraph_id: 17 },
          target_locator: { property: "employer" },
          emitter_kind: "agent",
          model_id: "claude-opus-4-7",
          conversation_id: "00000000-0000-4000-8000-000000000003",
          created_by: "00000000-0000-4000-8000-000000000004",
        },
      ],
    };
    const fetchMock = mockFetch(responseBody);

    const res = await fetchAssetCitations("entity", entityId);

    expect(fetchMock).toHaveBeenCalledTimes(1);
    const calledUrl = String(fetchMock.mock.calls[0][0]);
    expect(calledUrl).toContain(`/assets/entity/${entityId}/citations`);
    expect(res.citations).toHaveLength(1);
    const cite = res.citations[0];
    expect(cite.direction).toBe("incoming");
    expect(cite.edge_type).toBe("quotes_from");
    expect(cite.locator).toEqual({ paragraph_id: 17 });
    expect(cite.emitter_kind).toBe("agent");
    // PR 24: backend now enriches each row with the cited/citing
    // asset's display name so the hover preview can render it
    // without a follow-up fetch.
    expect(cite.other_name).toBe("Methodology section.pdf");
    expect(cite.accessible).toBe(true);
  });

  it("parses other_name=null when the cited asset was hard-deleted", async () => {
    // PR 24: when the source row is missing (deleted after the
    // edge was recorded), ``other_name`` comes back null. The
    // hover preview falls back to "${kind} ${id.slice(0, 8)}" in
    // that case.
    mockFetch({
      asset_kind: "entity",
      asset_id: entityId,
      citations: [
        {
          edge_id: "edge-1",
          direction: "incoming",
          other_kind: "document",
          other_id: "00000000-0000-4000-8000-000000000002",
          other_name: null,
          accessible: false,
          edge_type: "quotes_from",
          locator: null,
          target_locator: null,
          emitter_kind: "system",
          model_id: null,
          conversation_id: null,
          created_by: null,
        },
      ],
    });

    const res = await fetchAssetCitations("entity", entityId);
    expect(res.citations[0].other_name).toBeNull();
    expect(res.citations[0].accessible).toBe(false);
  });

  it("returns an empty list when the endpoint reports none", async () => {
    mockFetch({
      asset_kind: "entity",
      asset_id: entityId,
      citations: [],
    });

    const res = await fetchAssetCitations("entity", entityId);
    expect(res.citations).toEqual([]);
  });
});
