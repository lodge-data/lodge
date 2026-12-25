import { describe, expect, it } from "vitest";
import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import {
  canMergeBinaryGraphInteractionIds,
  mergeBinaryGraphInteractionIds,
} from "./binaryGraphInteractionIds";

const meta = {
  total_entities: 2,
  total_relationships: 0,
  returned_nodes: 2,
  returned_edges: 0,
  communities_detected: 1,
  type_counts: { coach: 2 },
  relationship_type_counts: {},
};

const arrays: PackedNetworkBinaryGraph["arrays"] = {
  nodeX: new Float32Array([0, 1]),
  nodeY: new Float32Array([0, 1]),
  // Empty is the v7 shape and a legal v8 one: no elevation for any node.
  nodeZ: new Float32Array(0),
  nodeXLow: new Float32Array([0, 0]),
  nodeYLow: new Float32Array([0, 0]),
  nodeDegree: new Uint8Array([1, 1]),
  nodePagerank: new Float32Array([0.5, 0.25]),
  nodeBetweenness: new Float32Array([0, 0]),
  nodeCommunity: new Int16Array([0, 0]),
  nodeLodRank: new Uint32Array([0, 1]),
  nodeMentionCount: new Uint16Array([1, 1]),
  nodeSourceDocumentCount: new Uint8Array([1, 1]),
  nodeColorCode: new Uint8Array(0),
  nodeColorValue: new Float32Array(0),
  nodeEntityTypeCode: new Uint8Array([0, 0]),
  nodeValidFrom: new Float64Array(0),
  nodeValidTo: new Float64Array(0),
  edgeSourceIndex: new Uint32Array(),
  edgeTargetIndex: new Uint32Array(),
  edgeLodRank: new Uint32Array(),
  edgeSourceCommunity: new Int16Array(),
  edgeTargetCommunity: new Int16Array(),
  edgeRelationshipTypeCode: new Uint8Array(),
  edgeIntraCommunity: new Uint8Array(),
  edgeValidFrom: new Float64Array(0),
  edgeValidTo: new Float64Array(0),
  edgeEvidenceClass: new Uint8Array(),
};

function packedGraph(
  overrides: Partial<PackedNetworkBinaryGraph>,
): PackedNetworkBinaryGraph {
  return {
    nodeCount: 2,
    edgeCount: 0,
    meta,
    entityTypes: ["coach"],
    relationshipTypes: [],
    interactionReady: true,
    coordinateSpace: "projection",
    arrays,
    nodeIdAt: (index) => `node-${index}`,
    nodeIndexOf: (id) =>
      id === "node-0" ? 0 : id === "node-1" ? 1 : undefined,
    nodeLabelAt: (index) => `Coach ${index}`,
    entityTypeAt: () => "coach",
    edgeIdAt: (index) => String(index),
    ...overrides,
  };
}

describe("mergeBinaryGraphInteractionIds", () => {
  it("uses ID-map labels when overview graph labels are placeholders", () => {
    const graph = packedGraph({
      interactionReady: false,
      nodeIdAt: (index) => `__overview:${index}`,
      nodeIndexOf: () => undefined,
      nodeLabelAt: (index) => `__overview:${index}`,
    });
    const ids = packedGraph({
      nodeIdAt: (index) => ["a", "b"][index] ?? "",
      nodeIndexOf: (id) => (id === "a" ? 0 : id === "b" ? 1 : undefined),
      nodeLabelAt: (index) => ["Dana Alder", "Gregor Tarn"][index] ?? "",
    });

    const merged = mergeBinaryGraphInteractionIds(graph, ids);

    expect(merged.interactionReady).toBe(true);
    expect(merged.nodeIdAt(1)).toBe("b");
    expect(merged.nodeIndexOf("b")).toBe(1);
    expect(merged.nodeLabelAt(0)).toBe("Dana Alder");
    expect(merged.nodeLabelAt(1)).toBe("Gregor Tarn");
  });

  it("keeps full graph labels when an ID-map lacks real labels", () => {
    const graph = packedGraph({
      interactionReady: false,
      nodeIdAt: (index) => ["a", "b"][index] ?? "",
      nodeIndexOf: (id) => (id === "a" ? 0 : id === "b" ? 1 : undefined),
      nodeLabelAt: (index) => ["Dana Alder", "Gregor Tarn"][index] ?? "",
    });
    const ids = packedGraph({
      nodeIdAt: (index) => ["a", "b"][index] ?? "",
      nodeIndexOf: (id) => (id === "a" ? 0 : id === "b" ? 1 : undefined),
      nodeLabelAt: (index) => `Loading ${index}`,
    });

    const merged = mergeBinaryGraphInteractionIds(graph, ids);

    expect(merged.interactionReady).toBe(true);
    expect(merged.nodeIndexOf("b")).toBe(1);
    expect(merged.nodeLabelAt(0)).toBe("Dana Alder");
    expect(merged.nodeLabelAt(1)).toBe("Gregor Tarn");
  });
});

describe("canMergeBinaryGraphInteractionIds", () => {
  const build = (signature: string) => ({
    ...meta,
    graph_projection: { status: "fresh" as const, signature, current_signature: signature },
  });

  it("refuses an id map from another projection build even when the node count matches", () => {
    const overview = packedGraph({ interactionReady: false, meta: build("build-a") });
    const ids = packedGraph({ meta: build("build-b") });
    expect(canMergeBinaryGraphInteractionIds(overview, ids)).toBe(false);
    expect(mergeBinaryGraphInteractionIds(overview, ids).interactionReady).toBe(false);
  });

  it("merges an id map from the same build", () => {
    const overview = packedGraph({ interactionReady: false, meta: build("build-a") });
    const ids = packedGraph({ meta: build("build-a") });
    expect(canMergeBinaryGraphInteractionIds(overview, ids)).toBe(true);
    expect(mergeBinaryGraphInteractionIds(overview, ids).interactionReady).toBe(true);
  });
});
