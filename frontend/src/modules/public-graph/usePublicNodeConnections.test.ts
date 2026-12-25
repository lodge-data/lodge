import { expect, it } from "vitest";
import type {
  GraphNode,
  GraphResponse,
} from "@/modules/network-analysis/types";
import { connectionsFromGraph } from "./usePublicNodeConnections";

function node(id: string, label: string, degree: number): GraphNode {
  return {
    id,
    label,
    entity_type: "organization",
    mention_count: 1,
    source_document_count: 1,
    metrics: { degree, pagerank: 0, betweenness: 0, community: 0 },
  };
}

it("lists incoming and outgoing neighbors, deduplicated and ranked", () => {
  const graph: GraphResponse = {
    nodes: [node("center", "Center", 2), node("a", "A", 4), node("b", "B", 9)],
    edges: [
      {
        id: "1",
        source: "center",
        target: "a",
        relationship_type: "supplies",
      },
      {
        id: "2",
        source: "b",
        target: "center",
        relationship_type: "owned_by",
      },
      {
        id: "3",
        source: "center",
        target: "a",
        relationship_type: "supplies",
      },
    ],
    meta: {
      total_entities: 3,
      total_relationships: 3,
      returned_nodes: 3,
      returned_edges: 3,
      communities_detected: 1,
      type_counts: {},
      relationship_type_counts: {},
    },
  };

  expect(
    connectionsFromGraph(graph, "center").map((connection) => ({
      id: connection.node.id,
      direction: connection.direction,
      relationship: connection.relationshipType,
    })),
  ).toEqual([
    { id: "b", direction: "incoming", relationship: "owned_by" },
    { id: "a", direction: "outgoing", relationship: "supplies" },
  ]);
});
