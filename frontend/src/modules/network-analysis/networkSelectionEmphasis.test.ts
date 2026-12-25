import { describe, expect, it } from "vitest";
import { buildBinaryGpuScene } from "./binaryGpuScene";
import { buildGpuNetworkScene } from "./network-gpu-scene";
import type { GraphNode } from "./types";

const nodes: GraphNode[] = ["selected", "other"].map((id, index) => ({
  id,
  label: `Part ${id}`,
  entity_type: "part",
  x: index * 100,
  y: 0,
  val: 4,
  mention_count: 1,
  source_document_count: 1,
  metrics: { degree: 1, pagerank: 0, betweenness: 0, community: 0 },
}));
const edges = [
  {
    id: "edge",
    source: "selected",
    target: "other",
    relationship_type: "uses",
    weight: 1,
  },
];

for (const binary of [false, true]) {
  describe(binary ? "binary GPU selection" : "GPU selection", () => {
    function scene(selectedNodeId: string | null, spotlightKeys?: Set<string>) {
      const args = {
        nodes,
        edges,
        selectedNodeId,
        spotlightKeys,
        highlightedPath: [],
        includeAllLabels: true,
      };
      if (binary) {
        const result = buildBinaryGpuScene(args);
        return {
          labels: result.labels,
          alpha: Array.from(result.nodeFillColors).filter(
            (_, i) => i % 4 === 3,
          ),
          edgeAlpha: result.edgeColors[3],
        };
      }
      const result = buildGpuNetworkScene(args);
      return {
        labels: result.labels,
        alpha: result.nodes.map((n) => n.fillColor[3]),
        edgeAlpha: result.edges[0].color[3],
      };
    }

    it("emphasizes the selected name, dims others and restores them on deselection", () => {
      const normal = scene(null);
      const picked = scene("selected");
      expect(picked.labels.find((n) => n.id === "selected")?.color).toEqual([
        0, 229, 255, 255,
      ]);
      expect(
        picked.labels.find((n) => n.id === "other")?.color[3],
      ).toBeLessThan(normal.labels[1].color[3]);
      expect(picked.alpha[0]).toBe(255);
      expect(picked.alpha[1]).toBeLessThan(normal.alpha[1]);
      expect(picked.edgeAlpha).toBeLessThan(normal.edgeAlpha);
      expect(scene(null)).toEqual(normal);
    });

    it("keeps the selected name bright outside an active type spotlight", () => {
      const picked = scene("selected", new Set(["person"]));
      expect(picked.labels.find((n) => n.id === "selected")?.color).toEqual([
        0, 229, 255, 255,
      ]);
      expect(picked.alpha[0]).toBe(255);
    });
  });
}
