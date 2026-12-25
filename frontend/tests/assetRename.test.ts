import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { renameAsset } from "../src/modules/asset-info/api";
import { formatVerb } from "../src/modules/activity/verbs";
import type { ActivityEntry } from "../src/modules/activity/api";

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

describe("renameAsset", () => {
  it("PATCHes the polymorphic asset name endpoint", async () => {
    const fetchSpy = mockFetch({
      kind: "document",
      id: "doc-id",
      name: "Renamed",
      old_name: "Original",
      renamed: true,
    });

    const result = await renameAsset("document", "doc-id", "Renamed");

    expect(fetchSpy).toHaveBeenCalledTimes(1);
    const [url, init] = fetchSpy.mock.calls[0] as [string, RequestInit];
    expect(url).toContain("/assets/document/doc-id/name");
    expect(init.method).toBe("PATCH");
    expect(JSON.parse(init.body as string)).toEqual({ name: "Renamed" });
    expect(result.renamed).toBe(true);
  });
});

describe("asset rename activity", () => {
  it("formats the recorded rename event", () => {
    const entry: ActivityEntry = {
      id: "event-id",
      verb: "asset.renamed",
      actor_id: "actor-id",
      actor_display_name: "Ada",
      project_id: "project-id",
      asset_kind: "document",
      asset_id: "asset-id",
      payload: { old_name: "Original", new_name: "Renamed" },
      emitted_at: "2026-05-14T00:00:00Z",
    };

    expect(formatVerb(entry)).toBe(
      'renamed document from "Original" to "Renamed"',
    );
  });
});
