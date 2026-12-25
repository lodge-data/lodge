import { useCallback, useRef } from "react";
import type { GraphNode } from "./types";
import type { BinaryGpuScene } from "./binaryGpuScene";

interface UseBinaryGpuLookupsParams {
  scene: BinaryGpuScene;
  nodes: GraphNode[];
}

export function useBinaryGpuLookups(params: UseBinaryGpuLookupsParams) {
  const { scene, nodes } = params;

  const nodeIndexLookupRef = useRef<{
    scene: BinaryGpuScene;
    lookup: Map<string, number>;
  } | null>(null);
  const getNodeIndexById = useCallback(
    (id: string): number | undefined => {
      const direct = scene.getNodeIndexById(id);
      if (direct !== undefined) return direct;
      if (!scene.interactionReady) return undefined;
      let cached = nodeIndexLookupRef.current;
      if (!cached || cached.scene !== scene) {
        const lookup = new Map<string, number>();
        for (let index = 0; index < scene.nodeCount; index += 1) {
          lookup.set(scene.getNodeId(index), index);
        }
        cached = { scene, lookup };
        nodeIndexLookupRef.current = cached;
      }
      return cached.lookup.get(id);
    },
    [scene],
  );
  const incidentEdgeLookupRef = useRef<{
    scene: BinaryGpuScene;
    lookup: Map<number, number[]>;
  } | null>(null);
  const getIncidentEdgeIndices = useCallback(
    (nodeIndices: Iterable<number>): Set<number> => {
      let cached = incidentEdgeLookupRef.current;
      if (!cached || cached.scene !== scene) {
        const lookup = new Map<number, number[]>();
        for (
          let edgeIndex = 0;
          edgeIndex < scene.edgeWidths.length;
          edgeIndex += 1
        ) {
          const sourceIndex = scene.edgeSourceNodeIndices[edgeIndex];
          const targetIndex = scene.edgeTargetNodeIndices[edgeIndex];
          let sourceEdges = lookup.get(sourceIndex);
          if (!sourceEdges) {
            sourceEdges = [];
            lookup.set(sourceIndex, sourceEdges);
          }
          sourceEdges.push(edgeIndex);
          let targetEdges = lookup.get(targetIndex);
          if (!targetEdges) {
            targetEdges = [];
            lookup.set(targetIndex, targetEdges);
          }
          targetEdges.push(edgeIndex);
        }
        cached = { scene, lookup };
        incidentEdgeLookupRef.current = cached;
      }
      const edgeIndices = new Set<number>();
      for (const nodeIndex of nodeIndices) {
        const edgesForNode = cached.lookup.get(nodeIndex);
        if (!edgesForNode) continue;
        for (const edgeIndex of edgesForNode) edgeIndices.add(edgeIndex);
      }
      return edgeIndices;
    },
    [scene],
  );
  const graphNodeLookupRef = useRef<{
    nodes: GraphNode[];
    lookup: Map<string, GraphNode>;
  } | null>(null);
  const getGraphNodeById = useCallback(
    (id: string): GraphNode | undefined => {
      let cached = graphNodeLookupRef.current;
      if (!cached || cached.nodes !== nodes) {
        const lookup = new Map<string, GraphNode>();
        for (const node of nodes) lookup.set(String(node.id), node);
        cached = { nodes, lookup };
        graphNodeLookupRef.current = cached;
      }
      return cached.lookup.get(id);
    },
    [nodes],
  );

  return { getNodeIndexById, getIncidentEdgeIndices, getGraphNodeById };
}
