import { styleEntityNodes } from "@/modules/network-analysis/mapping-visuals";
import type { MultiSelectOption } from "@/components/ui/multi-select-popover";
import type { PackedNetworkBinaryGraph } from "@/modules/network-analysis/network-binary-format";
import type { GraphNode, GraphResponse, LegendEntry } from "@/modules/network-analysis/types";

export function publicGraphNodeById(
  nodes: GraphNode[],
  binaryGraph: PackedNetworkBinaryGraph | null,
  nodeId: string,
): GraphNode | undefined {
  const plain = nodes.find((node) => node.id === nodeId);
  if (plain || !binaryGraph?.interactionReady) return plain;
  const index = binaryGraph.nodeIndexOf(nodeId);
  if (index === undefined) return undefined;
  return {
    id: nodeId,
    label: binaryGraph.nodeLabelAt(index),
    entity_type: binaryGraph.entityTypeAt(index),
    mention_count: binaryGraph.arrays.nodeMentionCount[index] ?? 0,
    source_document_count:
      binaryGraph.arrays.nodeSourceDocumentCount[index] ?? 0,
    metrics: {
      degree: binaryGraph.arrays.nodeDegree[index] ?? 0,
      pagerank: binaryGraph.arrays.nodePagerank[index] ?? 0,
      betweenness: binaryGraph.arrays.nodeBetweenness[index] ?? 0,
      community: binaryGraph.arrays.nodeCommunity[index] ?? 0,
    },
    x: binaryGraph.arrays.nodeX[index] ?? 0,
    y: binaryGraph.arrays.nodeY[index] ?? 0,
    lod_rank: binaryGraph.arrays.nodeLodRank[index] ?? index,
  };
}

export function publicBinaryLegendEntries(
  graph: PackedNetworkBinaryGraph | null,
): LegendEntry[] {
  if (!graph) return [];
  const samples = graph.entityTypes.map((entityType, index) => ({
    id: entityType,
    label: entityType,
    entity_type: entityType,
    mention_count: 0,
    source_document_count: 0,
    metrics: { degree: 0, pagerank: 0, betweenness: 0, community: index },
  }));
  return styleEntityNodes(samples, {
    colorMode: "entity_type",
    typeColors: new Map(),
  })
    .map((node) => ({
      key: node.entity_type,
      label: node.entity_type,
      color: node.color ?? "#6366f1",
      count: graph.meta.type_counts[node.entity_type] ?? 0,
    }))
    .sort((left, right) => right.count - left.count);
}

export function countOptions(
  counts: Record<string, number>,
): MultiSelectOption[] {
  return Object.entries(counts)
    .sort((left, right) => right[1] - left[1])
    .map(([value, count]) => ({
      value,
      label: value.replace(/_/g, " "),
      count,
    }));
}

export const EMPTY_PUBLIC_GRAPH: GraphResponse = {
  nodes: [],
  edges: [],
  meta: {
    total_entities: 0,
    total_relationships: 0,
    returned_nodes: 0,
    returned_edges: 0,
    communities_detected: 0,
    type_counts: {},
    relationship_type_counts: {},
  },
};
