import type { PackedNetworkBinaryGraph } from "./network-binary-format";
import { cssColor } from "@lodge-labs/gpu-graph";
import { buildNodeColorSource } from "./nodeColorSource";
import { COLOR_SELECTION_ENTITY_TYPE, type ColorSelection, type GraphEdge, type GraphNode } from "./types";

/**
 * Materialize a packed projection into plain ``{ nodes, edges }`` for the
 * canvas-2d force renderer used when WebGL is unavailable.
 *
 * Unlike ``parseNetworkBinaryGraph`` (which reconstructs a raw ``GraphResponse``
 * from a buffer), this reads an already-parsed packed graph and produces
 * render-ready nodes: each node is pinned (``fx``/``fy`` set to its precomputed
 * ``x``/``y``) so ``react-force-graph`` draws the projected layout instead of
 * re-simulating 15k nodes, carries a ``lod_rank`` for level-of-detail culling,
 * and gets a palette ``color``. Size is applied separately by the caller
 * (``withNodeSizes``), so changing the size mode never re-materializes. Node ids,
 * labels and entity types come from the packed accessors so click/right-click
 * still resolve against the same entities the GPU path uses.
 */
export function materializeBinaryGraphForForce(
  packed: PackedNetworkBinaryGraph,
  selection: ColorSelection = COLOR_SELECTION_ENTITY_TYPE,
  entityTypeColors?: ReadonlyMap<string, string>,
): {
  nodes: GraphNode[];
  edges: GraphEdge[];
} {
  const {
    nodeX,
    nodeY,
    nodeDegree,
    nodePagerank,
    nodeBetweenness,
    nodeCommunity,
    nodeLodRank,
    nodeMentionCount,
    nodeSourceDocumentCount,
    edgeSourceIndex,
    edgeTargetIndex,
    edgeLodRank,
    edgeSourceCommunity,
    edgeTargetCommunity,
    edgeRelationshipTypeCode,
    edgeIntraCommunity,
    edgeValidFrom,
    edgeValidTo,
  } = packed.arrays;

  const nodeIds = new Array<string>(packed.nodeCount);
  const nodes: GraphNode[] = new Array(packed.nodeCount);
  const colorAt = buildNodeColorSource(packed, selection, entityTypeColors).colorAt;
  for (let index = 0; index < packed.nodeCount; index += 1) {
    const id = packed.nodeIdAt(index);
    nodeIds[index] = id;
    const x = nodeX[index] ?? 0;
    const y = nodeY[index] ?? 0;
    const degree = nodeDegree[index] ?? 0;
    nodes[index] = {
      id,
      label: packed.nodeLabelAt(index),
      entity_type: packed.entityTypeAt(index),
      mention_count: nodeMentionCount[index] ?? 0,
      source_document_count: nodeSourceDocumentCount[index] ?? 0,
      metrics: {
        degree,
        pagerank: nodePagerank[index] ?? 0,
        betweenness: nodeBetweenness[index] ?? 0,
        community: nodeCommunity[index] ?? 0,
      },
      x,
      y,
      // Pin to the projected position so the frozen simulation never moves it.
      fx: x,
      fy: y,
      lod_rank: nodeLodRank[index] ?? index,
      color: cssColor(colorAt(index)),
    };
  }

  const edgeCount = edgeSourceIndex.length;
  const edges: GraphEdge[] = new Array(edgeCount);
  for (let index = 0; index < edgeCount; index += 1) {
    const sourceIndex = edgeSourceIndex[index] ?? 0;
    const targetIndex = edgeTargetIndex[index] ?? 0;
    edges[index] = {
      id: packed.edgeIdAt(index),
      source: nodeIds[sourceIndex] ?? String(sourceIndex),
      target: nodeIds[targetIndex] ?? String(targetIndex),
      source_index: sourceIndex,
      target_index: targetIndex,
      relationship_type:
        packed.relationshipTypes[edgeRelationshipTypeCode[index] ?? 0] ??
        "related_to",
      lod_rank: edgeLodRank[index] ?? index,
      source_community: edgeSourceCommunity[index] ?? 0,
      target_community: edgeTargetCommunity[index] ?? 0,
      intra_community: (edgeIntraCommunity[index] ?? 0) === 1,
      valid_from: Number.isNaN(edgeValidFrom[index] ?? NaN)
        ? null
        : (edgeValidFrom[index] as number),
      valid_to: Number.isNaN(edgeValidTo[index] ?? NaN)
        ? null
        : (edgeValidTo[index] as number),
    };
  }

  return { nodes, edges };
}
