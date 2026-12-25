import type { PackedNetworkBinaryGraph } from "./network-binary-format";

/**
 * The id map is index-aligned with the overview, so it may only be merged when
 * both come from the same projection build. Equal node counts alone are not
 * enough: a rebuilt projection can keep the count and reorder the nodes, which
 * would put every name on the wrong node.
 */
export function canMergeBinaryGraphInteractionIds(
  graph: PackedNetworkBinaryGraph,
  ids: PackedNetworkBinaryGraph,
): boolean {
  if (!ids.interactionReady || ids.nodeCount !== graph.nodeCount) return false;
  const graphBuild = graph.meta.graph_projection?.signature;
  const idsBuild = ids.meta.graph_projection?.signature;
  return !graphBuild || !idsBuild || graphBuild === idsBuild;
}

export function mergeBinaryGraphInteractionIds(
  graph: PackedNetworkBinaryGraph,
  ids: PackedNetworkBinaryGraph,
): PackedNetworkBinaryGraph {
  if (!canMergeBinaryGraphInteractionIds(graph, ids)) return graph;
  const nodeLabelAt = (index: number): string => {
    const graphId = graph.nodeIdAt(index);
    const graphLabel = graph.nodeLabelAt(index);
    const idsLabel = ids.nodeLabelAt(index);
    const trimmedGraphLabel = graphLabel.trim();
    const trimmedIdsLabel = idsLabel.trim();
    if (
      trimmedGraphLabel.length === 0 ||
      trimmedGraphLabel === graphId ||
      trimmedGraphLabel === "Loading..." ||
      trimmedGraphLabel.startsWith("__overview:")
    ) {
      return trimmedIdsLabel === "Loading..." ? ids.nodeIdAt(index) : idsLabel;
    }
    return graphLabel;
  };
  return {
    ...graph,
    interactionReady: true,
    hasNodeLabels: true,
    nodeIdAt: ids.nodeIdAt,
    nodeIndexOf: ids.nodeIndexOf,
    nodeLabelAt,
  };
}

/**
 * Give a window packed without names the names from the layer's id map, joined
 * by entity id rather than by index: a window can be a subset of the id map's
 * nodes, and a name is only attached to the entity it belongs to.
 */
export function attachNodeLabelsById(
  graph: PackedNetworkBinaryGraph,
  ids: PackedNetworkBinaryGraph,
): PackedNetworkBinaryGraph {
  if (!ids.interactionReady) return graph;
  const nodeLabelAt = (index: number): string => {
    const id = graph.nodeIdAt(index);
    const idsIndex = ids.nodeIndexOf(id);
    const label = idsIndex === undefined ? "" : ids.nodeLabelAt(idsIndex).trim();
    return label && label !== "Loading..." ? label : graph.nodeLabelAt(index);
  };
  return { ...graph, hasNodeLabels: true, nodeLabelAt };
}
