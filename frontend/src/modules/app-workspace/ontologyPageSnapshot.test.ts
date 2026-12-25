import { describe, expect, it, vi } from "vitest";
import {
  createOntologyReads,
  CURRENT_PROJECT,
} from "../../../../sdks/typescript/src/ontology";
import { AppApiJsonBuffer, dispatchAppApiRpc } from "./appApiProxyBridge";
import { apiFetch, apiFetchArrayBuffer } from "@/api/client";

vi.mock("@/api/client", () => ({
  apiFetch: vi.fn(),
  apiFetchArrayBuffer: vi.fn(),
}));

describe("projected entity page snapshots", () => {
  it("preserves snapshots through the shared SDK for scoped POST pages", async () => {
    vi.mocked(apiFetch).mockClear();
    vi.mocked(apiFetchArrayBuffer).mockClear();
    const item = {
      id: "00000000-0000-4000-8000-000000000001",
      properties: { reading: 1 },
      relationships: [
        {
          id: "link",
          entity_id: "canonical-target",
          relationship_type: "belongs_to",
        },
      ],
      relationships_window: {
        limit: 2,
        returned: 1,
        total: 1,
        has_more: false,
      },
      timeseries_snapshot: {
        as_of: "2025-02-01T00:00:00Z",
        values: [{ property_name: "reading", value: 2 }],
      },
    };
    vi.mocked(apiFetchArrayBuffer).mockResolvedValue(
      new TextEncoder().encode(
        JSON.stringify({ items: [item], has_more: false }),
      ).buffer,
    );
    const reads = createOntologyReads(
      {
        get: vi.fn(),
        post: async (path, query, body) => {
          const response = await dispatchAppApiRpc(
            "project-1",
            { method: "POST", path, query, body },
            new AbortController().signal,
          );
          return response instanceof AppApiJsonBuffer
            ? JSON.parse(new TextDecoder().decode(response.buffer))
            : response;
        },
      },
      CURRENT_PROJECT,
    );
    const result = await reads.listEntities({
      fields: ["reading"],
      snapshotFields: ["reading"],
      relationshipLimit: 2,
      snapshotAsOf: "2025-02-01T00:00:00Z",
      relationshipType: "coaches",
      relatedEntityIds: [item.id],
    });
    expect(apiFetch).not.toHaveBeenCalled();
    expect(apiFetchArrayBuffer).toHaveBeenCalledTimes(1);
    const [url, init] = vi.mocked(apiFetchArrayBuffer).mock.calls[0];
    const query = new URL(String(url), "https://lodge.test").searchParams;
    expect(query.get("project_id")).toBe("project-1");
    expect(query.get("relationship_limit")).toBe("2");
    expect(query.get("snapshot_as_of")).toBe(item.timeseries_snapshot.as_of);
    expect(query.getAll("snapshot_fields")).toEqual(["reading"]);
    expect(init?.method).toBe("POST");
    expect(JSON.parse(String(init?.body))).toEqual({ entity_ids: [item.id] });
    expect(result.items).toEqual([item]);
  });

  it("carries the timestamp through the governed bridge without extra reads", async () => {
    vi.mocked(apiFetch).mockClear();
    vi.mocked(apiFetchArrayBuffer).mockClear();
    const item = {
      id: "record",
      properties: { reading: 1 },
      timeseries_snapshot: {
        as_of: "2025-02-01T00:00:00Z",
        values: [{ property_name: "reading", value: 2 }],
      },
    };
    vi.mocked(apiFetchArrayBuffer).mockResolvedValue(
      new TextEncoder().encode(
        JSON.stringify({ items: [item], has_more: false }),
      ).buffer,
    );
    const reads = createOntologyReads(
      {
        get: async (path, query) => {
          const response = await dispatchAppApiRpc(
            "project-1",
            { method: "GET", path, query },
            new AbortController().signal,
          );
          return response instanceof AppApiJsonBuffer
            ? JSON.parse(new TextDecoder().decode(response.buffer))
            : response;
        },
        post: vi.fn(),
      },
      CURRENT_PROJECT,
    );
    const result = await reads.listEntities({
      fields: ["reading"],
      snapshotFields: ["reading"],
      snapshotAsOf: "2025-02-01T00:00:00Z",
    });
    expect(apiFetch).not.toHaveBeenCalled();
    expect(apiFetchArrayBuffer).toHaveBeenCalledTimes(1);
    const url = new URL(
      String(vi.mocked(apiFetchArrayBuffer).mock.calls[0][0]),
      "https://lodge.test",
    );
    expect(url.searchParams.get("snapshot_as_of")).toBe("2025-02-01T00:00:00Z");
    expect(url.searchParams.getAll("snapshot_fields")).toEqual(["reading"]);
    expect(url.searchParams.get("project_id")).toBe("project-1");
    expect(result.items).toEqual([item]);
  });

  it("rejects unprojected, summary and malformed snapshot requests before transport", async () => {
    const transport = { get: vi.fn(), post: vi.fn() };
    const reads = createOntologyReads(transport, CURRENT_PROJECT);
    await expect(
      reads.listEntities({ snapshotAsOf: "2025-02-01T00:00:00Z" }),
    ).rejects.toThrow("requires fields");
    await expect(
      reads.listEntities({
        fields: ["reading"],
        view: "summary",
        snapshotAsOf: "2025-02-01T00:00:00Z",
      }),
    ).rejects.toThrow("view=full");
    await expect(
      reads.listEntities({ fields: ["reading"], snapshotAsOf: "invalid" }),
    ).rejects.toThrow("ISO 8601");
    await expect(
      reads.listEntities({ fields: ["reading"], snapshotFields: ["reading"] }),
    ).rejects.toThrow("requires snapshotAsOf");
    expect(transport.get).not.toHaveBeenCalled();
    expect(transport.post).not.toHaveBeenCalled();
  });
});
