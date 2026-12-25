import { describe, expect, it } from "vitest";
import { buildBinaryGpuScene } from "./binaryGpuScene";
import { buildPackedBinaryGpuScene } from "./binaryGpuPackedScene";
import { buildGpuNetworkScene } from "./network-gpu-scene";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import type { GraphEdge, GraphNode } from "./types";

function fixture(edgeCount: number) {
  const nodes: GraphNode[] = Array.from({ length: edgeCount + 1 }, (_, i) => ({
    id: `n${i}`, label: `Node ${i}`, entity_type: "entity", properties: {},
    mention_count: 1, source_document_count: 1,
    metrics: { degree: 2, pagerank: 1, betweenness: 0, community: 0 },
    x: i, y: i % 2, val: 4, color: "#6366f1",
  }));
  const edges: GraphEdge[] = Array.from({ length: edgeCount }, (_, i) => ({
    id: `e${i}`, source: `n${i}`, target: `n${i + 1}`, relationship_type: "link",
    lod_rank: 3_000_000_000 + i * 17, valid_from: 100, valid_to: 100,
  }));
  const nodeCount = nodes.length;
  const packed = {
    nodeCount, edgeCount, interactionReady: true, coordinateSpace: "layout",
    entityTypes: ["entity"], metricMax: { pagerank: 1 },
    nodeIdAt: (i: number) => nodes[i]!.id,
    nodeIndexOf: (id: string) => nodes.findIndex(n => n.id === id),
    nodeLabelAt: (i: number) => nodes[i]!.label,
    entityTypeAt: () => "entity",
    arrays: {
      nodeX: Float32Array.from(nodes, n => n.x!),
      nodeY: Float32Array.from(nodes, n => n.y!),
      nodeDegree: new Uint32Array(nodeCount).fill(2),
      nodePagerank: new Float32Array(nodeCount).fill(1),
      nodeBetweenness: new Float32Array(nodeCount),
      nodeMentionCount: new Uint32Array(nodeCount).fill(1),
      nodeEntityTypeCode: new Uint8Array(nodeCount),
      nodeCommunity: new Int32Array(nodeCount),
      nodeColorCode: new Uint8Array(nodeCount),
      nodeColorValue: new Float32Array(nodeCount),
      nodeValidFrom: new Float64Array(0),
      nodeValidTo: new Float64Array(0),
      edgeSourceIndex: Uint32Array.from(edges, (_, i) => i),
      edgeTargetIndex: Uint32Array.from(edges, (_, i) => i + 1),
      edgeLodRank: Uint32Array.from(edges, e => e.lod_rank!),
      edgeValidFrom: new Float64Array(edgeCount).fill(100),
      edgeValidTo: new Float64Array(edgeCount).fill(100),
    },
  } as unknown as PackedNetworkBinaryGraph;
  return { nodes, edges, packed };
}

for (const renderer of ["packed", "binary", "gpu"] as const) {
  describe(`${renderer} relationship draw budget`, () => {
    function render(count: number, limit: number | null, selectedNodeId: string | null = null, hiddenIds?: Set<string>) {
      const { nodes, edges, packed } = fixture(count);
      const args = { nodes, edges, edgeLodLimit: limit, selectedNodeId, hiddenIds, highlightedPath: [], includeAllLabels: false };
      if (renderer === "packed") return buildPackedBinaryGpuScene({
        graph: packed, ...args, protectIncidentEdges: selectedNodeId !== null,
      });
      return renderer === "binary" ? buildBinaryGpuScene(args) : buildGpuNetworkScene(args);
    }

    it("draws all loaded relationships below the budget even with large sparse ranks", () => {
      const scene = render(328, 5_000);
      expect(scene.edgeStats.rendered).toBe(328);
      expect(scene.edgeStats.hiddenByLod).toBe(0);
    });

    it("samples the loaded population when it exceeds the budget", () => {
      const scene = render(20, 5);
      expect(scene.edgeStats.rendered).toBe(5);
      expect(scene.edgeStats.hiddenByLod).toBe(15);
    });

    it("keeps selected incident relationships as well as the overview", () => {
      expect(render(20, 5, "n2").edgeStats.rendered).toBe(7);
    });

    it("honors a zero budget but still shows the selected node's relationships", () => {
      expect(render(20, 0).edgeStats.rendered).toBe(0);
      expect(render(20, 0, "n2").edgeStats.rendered).toBe(2);
    });

    it("retains the hidden-node filter with all relationships in budget", () => {
      expect(render(20, 100, null, new Set(["n2"])).edgeStats.rendered).toBe(18);
    });

    it("draws every relationship when there is no budget", () => {
      expect(render(20, null).edgeStats.rendered).toBe(20);
    });
  });
}
