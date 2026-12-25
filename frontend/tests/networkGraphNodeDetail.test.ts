import { describe, expect, it } from "vitest";
import { buildGraphNodeEntityDetail } from "@/modules/network-analysis/graphNodeDetail";
import type {
  GraphEdge,
  GraphNode,
} from "@/modules/network-analysis/types";

const metrics = {
  degree: 1,
  pagerank: 0.25,
  betweenness: 0.5,
  community: 2,
};

function node(id: string, label: string, entityType: string): GraphNode {
  return {
    id,
    label,
    entity_type: entityType,
    properties: { label },
    mention_count: 3,
    source_document_count: 1,
    metrics,
  };
}

describe("buildGraphNodeEntityDetail", () => {
  it("builds incident incoming and outgoing relationships for a selected graph node", () => {
    const nodes = [
      node("a", "Alpha", "company"),
      node("b", "Beta", "drug"),
      node("c", "Gamma", "trial"),
    ];
    const edges: GraphEdge[] = [
      {
        id: "ab",
        source: "a",
        target: "b",
        relationship_type: "treats",
        confidence: 0.8,
      },
      {
        id: "ca",
        source: "c",
        target: "a",
        relationship_type: "studies",
        confidence: 0.7,
      },
    ];

    const detail = buildGraphNodeEntityDetail("a", nodes, edges);

    expect(detail?.canonical_name).toBe("Alpha");
    expect(detail?.relationships).toEqual([
      expect.objectContaining({
        direction: "outgoing",
        relationship_type: "treats",
        entity_id: "b",
        entity_name: "Beta",
      }),
      expect.objectContaining({
        direction: "incoming",
        relationship_type: "studies",
        entity_id: "c",
        entity_name: "Gamma",
      }),
    ]);
  });

  it("returns null when the selected node is outside the rendered graph", () => {
    expect(buildGraphNodeEntityDetail("missing", [], [])).toBeNull();
  });
});
