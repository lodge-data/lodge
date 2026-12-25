import { describe, expect, it } from "vitest";
import { decodeGraph, encodeGraph } from "../src/format.ts";

function sample() {
  return {
    nodeCount: 3,
    ids: Uint32Array.from([10, 11, 12]),
    positions: Float32Array.from([0, 0, 1.5, -2, 3, 4]),
    lodRank: Uint32Array.from([2, 0, 1]),
    radii: Float32Array.from([1, 2, 3]),
    colors: Uint8Array.from([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]),
    categories: Uint16Array.from([0, 7, 65535]),
    labels: ["alpha", null, "東京"],
    edgeCount: 2,
    edges: Uint32Array.from([0, 1, 1, 2]),
  };
}

describe("ggraph format", () => {
  it("round-trips every column", () => {
    const graph = decodeGraph(encodeGraph(sample()));
    expect(graph.nodeCount).toBe(3);
    expect([...graph.ids]).toEqual([10, 11, 12]);
    expect([...graph.positions]).toEqual([0, 0, 1.5, -2, 3, 4]);
    expect([...graph.lodRank]).toEqual([2, 0, 1]);
    expect([...(graph.radii ?? [])]).toEqual([1, 2, 3]);
    expect([...(graph.colors ?? [])]).toEqual([1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12]);
    expect([...(graph.categories ?? [])]).toEqual([0, 7, 65535]);
    expect([...graph.edges]).toEqual([0, 1, 1, 2]);
    expect(graph.labelAt?.(0)).toBe("alpha");
    expect(graph.labelAt?.(1)).toBeNull();
    expect(graph.labelAt?.(2)).toBe("東京");
  });

  it("omits optional columns it was not given", () => {
    const { radii: _r, colors: _c, categories: _k, labels: _l, ...bare } = sample();
    const graph = decodeGraph(encodeGraph(bare));
    expect(graph.radii).toBeUndefined();
    expect(graph.colors).toBeUndefined();
    expect(graph.categories).toBeUndefined();
    expect(graph.labelAt).toBeUndefined();
  });

  it("decodes a buffer handed over at an unaligned offset", () => {
    const bytes = encodeGraph(sample());
    const padded = new Uint8Array(bytes.length + 1);
    padded.set(bytes, 1);
    expect([...decodeGraph(padded.subarray(1)).edges]).toEqual([0, 1, 1, 2]);
  });

  it("rejects truncated files and bad magic instead of returning a partial graph", () => {
    const bytes = encodeGraph(sample());
    expect(() => decodeGraph(bytes.subarray(0, bytes.length - 8))).toThrow(/truncated/);
    const wrong = bytes.slice();
    wrong[0] = 0;
    expect(() => decodeGraph(wrong)).toThrow(/magic/);
  });

  it("rejects label offsets that run backwards instead of returning wrong labels", () => {
    const bytes = encodeGraph(sample());
    // "alpha", null, "東京" are stored as offsets 0, 5, 5, 11.
    const words = new Uint32Array(bytes.buffer, bytes.byteOffset, bytes.byteLength >> 2);
    const at = words.findIndex(
      (word, index) =>
        word === 0 && words[index + 1] === 5 && words[index + 2] === 5 && words[index + 3] === 11,
    );
    expect(at).toBeGreaterThan(0);
    words[at + 1] = 9;
    expect(() => decodeGraph(bytes)).toThrow(/label offsets decrease at node 1/);
  });

  it("rejects an edge endpoint outside the node set", () => {
    const graph = sample();
    graph.edges = Uint32Array.from([0, 1, 1, 9]);
    expect(() => decodeGraph(encodeGraph(graph))).toThrow(/outside 3 nodes/);
  });

  it("refuses to encode mismatched column lengths", () => {
    const graph = sample();
    graph.lodRank = Uint32Array.from([0, 1]);
    expect(() => encodeGraph(graph)).toThrow(/lodRank has 2 values, expected 3/);
  });
});
