import { ReactFlow, type Edge } from "@xyflow/react";
import {
  CanvasSheet,
  canvasSurfaceClass,
  canvasSurfaceProps,
} from "@/modules/canvas";
import { OperationsFlowNode } from "./OperationsFlowNode";
import type { OperationsGraphNode } from "./operationsGraphModel";
import { useI18n } from "@/lib/i18n";

const nodeTypes = { operations: OperationsFlowNode };

export function OperationsEffectsMap({
  nodes,
  edges,
  onOpenNode,
}: {
  nodes: OperationsGraphNode[];
  edges: Edge[];
  onOpenNode: (nodeId: string) => void;
}) {
  const { t: i18nT } = useI18n();
  if (nodes.length === 0) {
    return (
      <div className="flex min-h-0 flex-1 items-center justify-center bg-background text-sm text-muted-foreground">
        {i18nT("Select an object or action to map its effects.")}
      </div>
    );
  }
  return (
    <div
      className={canvasSurfaceClass({
        className: "relative min-h-0 flex-1 overflow-hidden",
      })}
      {...canvasSurfaceProps(false)}
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.28 }}
        minZoom={0.2}
        maxZoom={1.8}
        nodesConnectable={false}
        nodesDraggable={false}
        proOptions={{ hideAttribution: true }}
        onNodeClick={(_event, node) => onOpenNode(node.id)}
      >
        <CanvasSheet
          minimapNodeColor={
            nodes.length > 10
              ? (node) => nodeColor(node as OperationsGraphNode)
              : undefined
          }
        />
      </ReactFlow>
    </div>
  );
}

/** Minimap swatches track the node rails, so the map reads as a shrunk canvas
 *  rather than a second colour scheme. */
function nodeColor(node: OperationsGraphNode) {
  if (node.data.kind === "action") return "var(--canvas-tone-action)";
  if (node.data.kind === "world") return "var(--canvas-tone-neutral)";
  return "var(--canvas-tone-primary)";
}
