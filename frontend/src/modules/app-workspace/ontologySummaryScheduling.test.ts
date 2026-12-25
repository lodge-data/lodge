import { describe, expect, it, vi } from "vitest";
import {
  createOntologyReads,
  CURRENT_PROJECT,
} from "../../../../sdks/typescript/src/ontology";

const ids = ["11111111-1111-4111-8111-111111111111"];
const options = {
  asOf: "2026-01-01",
  propertyNames: ["value"],
  historySummary: {
    start: "2025-01-01",
    end: "2026-01-01",
    anchorProperty: "value",
  },
};
function deferred() {
  let resolve!: (value: unknown) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<unknown>((yes, no) => {
    resolve = yes;
    reject = no;
  });
  return { promise, resolve, reject };
}

describe("ontology summary scheduling", () => {
  it("enforces scheduling through the shared SDK transport", async () => {
    const pending = deferred();
    const rpc = vi.fn().mockReturnValue(pending.promise);
    const sdk = createOntologyReads(
      {
        get: (path, query) => rpc("api", { method: "GET", path, query }),
        post: (path, query, body) =>
          rpc("api", { method: "POST", path, query, body }),
      },
      CURRENT_PROJECT,
    );
    const reads = Array.from({ length: 3 }, () =>
      sdk.getEntitiesTimeSeriesSnapshot(ids, options),
    );
    expect(rpc).toHaveBeenCalledTimes(2);
    expect(rpc.mock.calls[0][1].query.project_id).toBe("current");
    pending.resolve({ items: [] });
    await Promise.all(reads);
    expect(rpc).toHaveBeenCalledTimes(3);
  });
  it("limits reads to two, preserves FIFO order, and releases capacity after errors", async () => {
    const requests = Array.from({ length: 4 }, deferred);
    const post = vi
      .fn()
      .mockImplementation(() => requests[post.mock.calls.length - 1].promise);
    const sdk = createOntologyReads({ get: vi.fn(), post }, "project");
    const reads = requests.map((_, index) =>
      sdk.getEntitiesTimeSeriesSnapshot(ids, {
        ...options,
        propertyNames: [String(index)],
      }),
    );
    const failed = expect(reads[0]).rejects.toThrow("busy");
    expect(post).toHaveBeenCalledTimes(2);
    requests[0].reject(new Error("busy"));
    await failed;
    expect(post).toHaveBeenCalledTimes(3);
    expect(post.mock.calls[2][2].property_names).toEqual(["2"]);
    requests[1].resolve({ items: [] });
    await reads[1];
    expect(post).toHaveBeenCalledTimes(4);
    expect(post.mock.calls[3][2].property_names).toEqual(["3"]);
    requests[2].resolve({ items: [] });
    requests[3].resolve({ items: [] });
    await Promise.all(reads.slice(1));
  });

  it("does not block snapshots or independent clients", async () => {
    const pending = deferred();
    const post = vi.fn().mockReturnValue(pending.promise);
    const transport = { get: vi.fn(), post };
    const first = createOntologyReads(transport, "first");
    const second = createOntologyReads(transport, "second");
    const reads = [
      first.getEntitiesTimeSeriesSnapshot(ids, options),
      first.getEntitiesTimeSeriesSnapshot(ids, options),
      first.getEntitiesTimeSeriesSnapshot(ids, { asOf: options.asOf }),
      second.getEntitiesTimeSeriesSnapshot(ids, options),
    ];
    expect(post).toHaveBeenCalledTimes(4);
    expect(post.mock.calls[3][1]).toEqual({ project_id: "second" });
    pending.resolve({ items: [] });
    await Promise.all(reads);
  });

  it("rejects excess queue entries and invalid inputs without losing accepted reads", async () => {
    const pending = deferred();
    const post = vi.fn().mockReturnValue(pending.promise);
    const sdk = createOntologyReads({ get: vi.fn(), post }, "project");
    const reads = Array.from({ length: 130 }, () =>
      sdk.getEntitiesTimeSeriesSnapshot(ids, options),
    );
    await expect(
      sdk.getEntitiesTimeSeriesSnapshot(["bad"], options),
    ).rejects.toThrow("UUID");
    await expect(
      sdk.getEntitiesTimeSeriesSnapshot(ids, options),
    ).rejects.toThrow("Too many queued");
    expect(post).toHaveBeenCalledTimes(2);
    pending.resolve({ items: [] });
    await Promise.all(reads);
    expect(post).toHaveBeenCalledTimes(130);
    await sdk.getEntitiesTimeSeriesSnapshot(ids, options);
    expect(post).toHaveBeenCalledTimes(131);
  });
});
