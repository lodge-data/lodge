import {
  ReactFlow,
  applyNodeChanges,
  type Connection,
  type Edge,
  type NodeChange,
  type ReactFlowInstance,
} from "@xyflow/react";
import { useEffect, useMemo, useRef, useState } from "react";

import {
  CanvasSheet,
  canvasSurfaceClass,
  canvasSurfaceProps,
} from "@/modules/canvas";

import {
  PipelineOutputPreviewDialog,
  type TestOutputPreview,
} from "./PipelineOutputPreviewDialog";

import { buildGraph } from "./pipelineCanvas/graphModel";
import { statusColor } from "./pipelineCanvas/statusColor";
import { PipelineCanvasContextMenu } from "./pipelineCanvas/PipelineCanvasContextMenu";
import { PipelineFlowNode } from "./pipelineCanvas/PipelineFlowNode";
import {
  NODE_HEIGHT,
  NODE_WIDTH,
  type CanvasMenu,
  type PipelineCanvasProps,
  type PipelineNodeData,
  type PipelineRFNode,
} from "./pipelineCanvas/types";
import { useI18n } from "@/lib/i18n";

export type {
  PipelineCanvasMenuAction,
  PipelineCanvasPosition,
} from "./pipelineCanvas/types";

export function PipelineCanvas({
  projectId,
  orderedNodes,
  triggers = [],
  triggersEnabled = true,
  graphNodesByKey,
  runNodesByKey,
  connectorsById = new Map(),
  nodeTypes: pipelineNodeTypes = [],
  transforms = [],
  onSelect,
  onSelectTrigger,
  onAddStartCondition,
  onConnectNodes,
  onDisconnectNodes,
  onMoveNode,
  onDeleteNode,
  onRunNode,
  onRunFromNode,
  createActions = [],
}: PipelineCanvasProps) {
  const { t: i18nT } = useI18n();
  const [selectedPreview, setSelectedPreview] =
    useState<TestOutputPreview | null>(null);
  const { nodes, edges } = useMemo(
    () =>
      buildGraph({
        translate: i18nT,
        projectId,
        orderedNodes,
        triggers,
        triggersEnabled,
        graphNodesByKey,
        runNodesByKey,
        connectorsById,
        nodeTypes: pipelineNodeTypes,
        transforms,
        onSelect,
        onSelectTrigger,
        onRunNode,
        onRunFromNode,
        onOpenOutputPreview: setSelectedPreview,
      }),
    [
      i18nT,
      connectorsById,
      graphNodesByKey,
      onSelect,
      onRunFromNode,
      onRunNode,
      orderedNodes,
      triggers,
      triggersEnabled,
      pipelineNodeTypes,
      projectId,
      runNodesByKey,
      transforms,
      onSelectTrigger,
    ],
  );
  const [flowNodes, setFlowNodes] = useState<PipelineRFNode[]>(nodes);
  const [flowEdges, setFlowEdges] = useState<Edge[]>(edges);
  const [menu, setMenu] = useState<CanvasMenu | null>(null);
  const draggingRef = useRef(false);
  const layoutSignatureRef = useRef("");
  const flowInstanceRef = useRef<ReactFlowInstance<
    PipelineRFNode,
    Edge
  > | null>(null);

  useEffect(() => {
    if (draggingRef.current) return;
    setFlowNodes(nodes);
    const signature = nodes
      .map(
        (node) =>
          `${node.id}:${Math.round(node.position.x)}:${Math.round(node.position.y)}`,
      )
      .join("|");
    if (
      layoutSignatureRef.current &&
      layoutSignatureRef.current !== signature
    ) {
      requestAnimationFrame(() =>
        flowInstanceRef.current?.fitView({ padding: 0.18, duration: 250 }),
      );
    }
    layoutSignatureRef.current = signature;
  }, [nodes]);

  useEffect(() => {
    setFlowEdges(edges);
  }, [edges]);

  const showMiniMap = flowNodes.length > 12;

  if (orderedNodes.length === 0 && triggers.length === 0) {
    return (
      <div
        className="relative flex h-[520px] items-center justify-center rounded-md border border-dashed border-border bg-muted/20 text-sm text-muted-foreground"
        onContextMenu={(event) => {
          event.preventDefault();
          const rect = event.currentTarget.getBoundingClientRect();
          setMenu({
            kind: "pane",
            x: event.clientX,
            y: event.clientY,
            position: {
              x: event.clientX - rect.left - NODE_WIDTH / 2,
              y: event.clientY - rect.top - NODE_HEIGHT / 2,
            },
          });
        }}
      >
        <div className="space-y-3 text-center">
          <div>{i18nT("No pipeline nodes yet.")}</div>
          {createActions.length > 0 && (
            <div className="flex flex-wrap justify-center gap-2">
              {createActions.map((action) => (
                <button
                  key={action.label}
                  type="button"
                  onClick={() => action.onSelect(null)}
                  disabled={action.disabled}
                  className="inline-flex items-center gap-1 rounded-md border border-border bg-background px-2.5 py-1.5 text-xs text-foreground shadow-sm disabled:cursor-not-allowed disabled:opacity-50"
                >
                  {action.icon}
                  {action.label}
                </button>
              ))}
            </div>
          )}
        </div>
        {menu && (
          <PipelineCanvasContextMenu
            menu={menu}
            createActions={createActions}
            onEdit={(node) => {
              setMenu(null);
              onSelect(node);
            }}
            onEditTrigger={onSelectTrigger}
            onClose={() => setMenu(null)}
          />
        )}
      </div>
    );
  }

  return (
    <div
      className={canvasSurfaceClass({
        className:
          "h-[560px] w-full overflow-hidden rounded-[3px] border border-border",
      })}
      {...canvasSurfaceProps(Boolean(onConnectNodes))}
      data-testid="managed-pipeline-canvas"
    >
      <ReactFlow
        nodes={flowNodes}
        edges={flowEdges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.18 }}
        minZoom={0.1}
        maxZoom={1.8}
        nodesConnectable={Boolean(onConnectNodes)}
        nodesDraggable={Boolean(onMoveNode)}
        onPaneClick={() => setMenu(null)}
        onPaneContextMenu={(event) => {
          event.preventDefault();
          const position =
            flowInstanceRef.current?.screenToFlowPosition({
              x: event.clientX,
              y: event.clientY,
            }) ?? null;
          setMenu({
            kind: "pane",
            x: event.clientX,
            y: event.clientY,
            position,
          });
        }}
        onInit={(instance) => {
          flowInstanceRef.current = instance;
        }}
        onNodeContextMenu={(event, rfNode) => {
          event.preventDefault();
          const data = rfNode.data as PipelineNodeData;
          if (data.trigger) {
            setMenu({
              kind: "trigger",
              x: event.clientX,
              y: event.clientY,
              trigger: data.trigger,
            });
            return;
          }
          setMenu({
            kind: "node",
            x: event.clientX,
            y: event.clientY,
            node: data.node,
          });
        }}
        onEdgeContextMenu={(event, edge) => {
          event.preventDefault();
          setMenu({
            kind: "edge",
            x: event.clientX,
            y: event.clientY,
            source: edge.source,
            target: edge.target,
          });
        }}
        onNodesChange={(changes: NodeChange<PipelineRFNode>[]) => {
          setFlowNodes((current) => applyNodeChanges(changes, current));
        }}
        onNodeDragStart={() => {
          draggingRef.current = true;
        }}
        onConnect={(connection: Connection) => {
          if (!onConnectNodes || !connection.source || !connection.target)
            return;
          onConnectNodes(connection.source, connection.target);
        }}
        onEdgeDoubleClick={(_event, edge) => {
          if (!onDisconnectNodes) return;
          onDisconnectNodes(edge.source, edge.target);
        }}
        onNodeDragStop={(_event, node) => {
          draggingRef.current = false;
          if (onMoveNode) onMoveNode(node.id, node.position);
        }}
        proOptions={{ hideAttribution: true }}
      >
        <CanvasSheet
          minimapNodeColor={
            showMiniMap
              ? (node) =>
                  statusColor(
                    (node.data as PipelineNodeData).runNode?.status ?? null,
                  )
              : undefined
          }
        />
      </ReactFlow>
      {menu && (
        <PipelineCanvasContextMenu
          menu={menu}
          createActions={createActions}
          onEdit={(node) => {
            setMenu(null);
            onSelect(node);
          }}
          onEditTrigger={
            onSelectTrigger
              ? (trigger) => {
                  setMenu(null);
                  onSelectTrigger(trigger);
                }
              : undefined
          }
          onAddStartCondition={
            onAddStartCondition
              ? () => {
                  setMenu(null);
                  onAddStartCondition();
                }
              : undefined
          }
          onDelete={
            onDeleteNode
              ? (node) => {
                  setMenu(null);
                  onDeleteNode(node);
                }
              : undefined
          }
          onRun={
            onRunNode
              ? (node) => {
                  setMenu(null);
                  onRunNode(node);
                }
              : undefined
          }
          onDeleteEdge={
            onDisconnectNodes
              ? (source, target) => {
                  setMenu(null);
                  onDisconnectNodes(source, target);
                }
              : undefined
          }
          onClose={() => setMenu(null)}
        />
      )}
      <PipelineOutputPreviewDialog
        output={selectedPreview}
        open={selectedPreview !== null}
        onOpenChange={(open) => {
          if (!open) setSelectedPreview(null);
        }}
      />
    </div>
  );
}

const nodeTypes = { pipeline: PipelineFlowNode };
