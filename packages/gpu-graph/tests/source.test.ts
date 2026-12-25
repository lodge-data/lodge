import { describe, expect, it } from "vitest";
import { createInMemoryWindowSource, type StaticGraph } from "../src/streaming/source.ts";

// Five nodes on a line at x = 0..4. Rank: node 2 most important, then 0, 4, 1, 3.
function lineGraph(): StaticGraph {
  return {
    nodeCount: 5,
    ids: Uint32Array.from([100, 101, 102, 103, 104]),
    positions: Float32Array.from([0, 0, 1, 0, 2, 0, 3, 0, 4, 0]),
    lodRank: Uint32Array.from([1, 3, 0, 4, 2]),
    labelAt: (index) => `n${index}`,
    edgeCount: 4,
    edges: Uint32Array.from([0, 1, 1, 2, 2, 3, 3, 4]),
  };
}

const everywhere = { minX: -10, minY: -10, maxX: 10, maxY: 10 };

describe("in-memory window source", () => {
  it("returns the lowest-rank nodes first and flags that more exist", async () => {
    const source = createInMemoryWindowSource(lineGraph());
    const window = await source.fetchWindow({ bounds: everywhere, maxNodes: 3, maxEdges: 10 });
    expect([...window.ids]).toEqual([102, 100, 104]);
    expect(window.hasMore).toBe(true);
    // Edges among the selected nodes only: none of 0-2, 2-4, 0-4 exist.
    expect(window.edgeCount).toBe(0);
  });

  it("restricts to the box and remaps edges to window-local indices", async () => {
    const source = createInMemoryWindowSource(lineGraph());
    const window = await source.fetchWindow({
      bounds: { minX: 0.5, minY: -1, maxX: 3.5, maxY: 1 },
      maxNodes: 10,
      maxEdges: 10,
    });
    expect([...window.ids]).toEqual([102, 101, 103]);
    expect(window.hasMore).toBe(false);
    const pairs = [];
    for (let edge = 0; edge < window.edgeCount; edge += 1) {
      pairs.push([window.ids[window.edges[edge * 2]], window.ids[window.edges[edge * 2 + 1]]].sort());
    }
    expect(pairs).toEqual([
      [101, 102],
      [102, 103],
    ]);
    expect(window.labelAt?.(0)).toBe("n2");
  });

  it("never emits an edge twice and respects the edge budget", async () => {
    const source = createInMemoryWindowSource(lineGraph());
    const all = await source.fetchWindow({ bounds: everywhere, maxNodes: 10, maxEdges: 10 });
    expect(all.edgeCount).toBe(4);
    const capped = await source.fetchWindow({ bounds: everywhere, maxNodes: 10, maxEdges: 1 });
    expect(capped.edgeCount).toBe(1);
  });

  it("reports the whole graph's extent", async () => {
    const source = createInMemoryWindowSource(lineGraph());
    expect(await source.extent()).toEqual({ minX: 0, minY: 0, maxX: 4, maxY: 0 });
  });

  it("rejects with AbortError when aborted", async () => {
    const source = createInMemoryWindowSource(lineGraph());
    const controller = new AbortController();
    const pending = source.fetchWindow({
      bounds: everywhere,
      maxNodes: 10,
      maxEdges: 10,
      signal: controller.signal,
    });
    controller.abort();
    await expect(pending).rejects.toMatchObject({ name: "AbortError" });
  });

  it("leaves no selection state behind between requests", async () => {
    const source = createInMemoryWindowSource(lineGraph());
    await source.fetchWindow({ bounds: everywhere, maxNodes: 2, maxEdges: 10 });
    const next = await source.fetchWindow({
      bounds: { minX: 2.5, minY: -1, maxX: 4.5, maxY: 1 },
      maxNodes: 10,
      maxEdges: 10,
    });
    expect([...next.ids]).toEqual([104, 103]);
    expect(next.edgeCount).toBe(1);
  });
});
