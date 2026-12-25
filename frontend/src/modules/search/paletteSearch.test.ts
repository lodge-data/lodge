import { beforeEach, describe, expect, it, vi } from "vitest";
import { ApiRequestError } from "@/api/client";
import { defineText } from "@/lib/i18n";
import { fetchProjectWorkspace } from "@/modules/workspace/api";
import { searchAssets } from "./api";
import { searchPaletteAssets } from "./paletteSearch";

vi.mock("./api", () => ({ searchAssets: vi.fn() }));
vi.mock("@/modules/workspace/api", () => ({ fetchProjectWorkspace: vi.fn() }));

const indexed = vi.mocked(searchAssets);
const workspace = vi.mocked(fetchProjectWorkspace);

describe("palette search fallback", () => {
  beforeEach(() => {
    vi.resetAllMocks();
    indexed.mockResolvedValue({ total: 0, hits: [], facets: {} });
    workspace.mockResolvedValue({
      project_id: "project-1", total: 1, total_exact: true, limit: 15, offset: 0,
      facets: [], tag_facets: [], search_degraded: false, search_warning: null,
      assets: [{
      id: "asset-1", kind: "document", name: "Flight plan", project_id: "project-1",
      owner_id: null, archived_at: null, quality_status: "no_rules", tags: [],
      tenant_id: null, created_at: "", updated_at: "", last_materialized_at: null,
      staleness: null, entity_type: null, size_metric: null, source_ref: null,
      thumbnail: null, avatar_url: null, live: null,
    }] });
  });

  it("uses the current project's Assets search when the index is empty", async () => {
    const signal = new AbortController().signal;
    const result = await searchPaletteAssets("Flight", "project-1", 15, signal);
    expect(result.nameSearch).toBe(true);
    expect(result.hits[0]).toMatchObject({ id: "asset-1", name: "Flight plan", project_id: "project-1" });
    expect(workspace).toHaveBeenCalledWith("project-1", expect.objectContaining({
      q: "Flight", limit: 15, signal, include_facets: false, include_live: false,
    }));
    expect(indexed).toHaveBeenCalledWith(expect.objectContaining({ projectIds: ["project-1"] }));
  });

  it("keeps indexed results without a second request", async () => {
    indexed.mockResolvedValue({ total: 1, hits: [{ id: "indexed" }] as never, facets: {} });
    expect(await searchPaletteAssets("Flight", "project-1", 15, new AbortController().signal))
      .toEqual({ hits: [{ id: "indexed" }], nameSearch: false });
    expect(workspace).not.toHaveBeenCalled();
  });

  it.each([new TypeError("Network failure"), new ApiRequestError({ status: 503, message: defineText("Unavailable") })])(
    "falls back when indexed search fails: %s", async (error) => {
      indexed.mockRejectedValue(error);
      const result = await searchPaletteAssets("Flight", "project-1", 15, new AbortController().signal);
      expect(result.hits).toHaveLength(1);
      expect(result.nameSearch).toBe(true);
    },
  );

  it.each([401, 403, 429])("does not bypass HTTP %s", async (status) => {
    const error = new ApiRequestError({ status, message: defineText("Denied") });
    indexed.mockRejectedValue(error);
    await expect(searchPaletteAssets("Flight", "project-1", 15, new AbortController().signal)).rejects.toBe(error);
    expect(workspace).not.toHaveBeenCalled();
  });

  it("does not invent a project scope outside a project", async () => {
    expect(await searchPaletteAssets("Flight", null, 15, new AbortController().signal))
      .toEqual({ hits: [], nameSearch: false });
    expect(workspace).not.toHaveBeenCalled();
  });

  it("does not retry a cancelled indexed request", async () => {
    const controller = new AbortController();
    indexed.mockImplementation(async () => {
      controller.abort();
      return { total: 0, hits: [], facets: {} };
    });
    await expect(searchPaletteAssets("Flight", "project-1", 15, controller.signal)).rejects.toMatchObject({ name: "AbortError" });
    expect(workspace).not.toHaveBeenCalled();
  });

  it("discards a fallback response after cancellation", async () => {
    const controller = new AbortController();
    workspace.mockImplementation(async () => {
      controller.abort();
      return { assets: [] } as never;
    });
    await expect(searchPaletteAssets("Flight", "project-1", 15, controller.signal)).rejects.toMatchObject({ name: "AbortError" });
  });

  it("surfaces fallback failures instead of presenting no matches", async () => {
    const error = new Error("Assets unavailable");
    workspace.mockRejectedValue(error);
    await expect(searchPaletteAssets("Flight", "project-1", 15, new AbortController().signal)).rejects.toBe(error);
  });
});
