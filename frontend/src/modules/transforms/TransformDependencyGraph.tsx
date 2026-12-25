import {
  Background,
  BackgroundVariant,
  BaseEdge,
  Controls,
  EdgeLabelRenderer,
  Handle,
  MarkerType,
  Position,
  ReactFlow,
  type Edge,
  type EdgeProps,
  type Node,
  type NodeProps,
} from "@xyflow/react";
import "@xyflow/react/dist/style.css";
import { memo, useMemo, type ReactNode } from "react";
import { FullscreenGraphButton } from "@/components/ui/fullscreen-graph-button";
import { useFullscreenTarget } from "@/hooks/useFullscreenTarget";
import { cn } from "@/lib/utils";
import { useI18n } from "@/lib/i18n";
import type { DependencyGraphResponse } from "./api";
import {
  EDGE_LABEL_HEIGHT,
  EDGE_LABEL_WIDTH,
  NODE_BADGE_ROW_PX,
  NODE_BORDER_PX,
  NODE_META_ROW_PX,
  NODE_NAME_LINE_PX,
  NODE_NAME_MAX_LINES,
  NODE_PADDING_X_PX,
  NODE_PADDING_Y_PX,
  NODE_ROW_GAP_PX,
  layoutTransformDependencyGraph,
  smoothEdgePath,
  type TransformGraphLayout,
  type TransformLayoutPoint,
} from "./transformDependencyGraphLayout";

const metaRowStyle = {
  height: NODE_META_ROW_PX,
  lineHeight: `${NODE_META_ROW_PX}px`,
};

/** One fixed-height metadata line; counted by transformNodeHeight. */
function NodeMetaRow({
  className,
  children,
}: {
  className: string;
  children: ReactNode;
}) {
  return (
    <div
      className={`shrink-0 truncate text-caption ${className}`}
      style={metaRowStyle}
    >
      {children}
    </div>
  );
}

interface TransformDependencyGraphProps {
  /** The full graph response from the backend. */
  graph: DependencyGraphResponse;
  /** Override the outer container's size. Defaults to a tall
   * inline block; the explorer page passes ``h-full w-full``
   * to fill the viewport. */
  className?: string;
  /** Optional click handler — receives the transform_id of the
   * clicked node. Used by the explorer to drill into a
   * transform's detail. */
  onNodeClick?: (transformId: string) => void;
}

interface TransformNodeData extends Record<string, unknown> {
  id: string;
  displayName: string;
  kind: string;
  scheduleCron: string | null;
  archivedAt: string | null;
  hasOutput: boolean;
  onClick?: (id: string) => void;
}

interface TransformEdgeData extends Record<string, unknown> {
  label: string;
  /** Interior dagre waypoints between the two handles. */
  waypoints: TransformLayoutPoint[];
  labelX: number;
  labelY: number;
}

type TransformRFNode = Node<TransformNodeData, "transform">;
type TransformRFEdge = Edge<TransformEdgeData, "transformDependency">;

export function TransformDependencyGraph({
  graph,
  className,
  onNodeClick,
}: TransformDependencyGraphProps) {
  const { t: i18nT } = useI18n();
  const placed = useMemo(() => layoutTransformDependencyGraph(graph), [graph]);
  const { nodes, edges } = useMemo(
    () => buildGraph(placed, onNodeClick, i18nT),
    [placed, i18nT, onNodeClick],
  );
  const {
    ref: graphRef,
    isFullscreen,
    toggleFullscreen,
  } = useFullscreenTarget<HTMLDivElement>();

  return (
    <div
      ref={graphRef}
      className={cn(
        "border-border bg-background relative rounded-md border",
        className ?? "h-[480px] w-full",
        isFullscreen && "!h-screen !w-screen rounded-none",
      )}
      data-testid="transform-dependency-graph"
      data-fullscreen={isFullscreen ? "true" : undefined}
    >
      <ReactFlow
        nodes={nodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        nodesDraggable={false}
        nodesConnectable={false}
        fitView
        fitViewOptions={{ padding: 0.08, maxZoom: 1 }}
        minZoom={0.05}
        proOptions={{ hideAttribution: true }}
      >
        <Background variant={BackgroundVariant.Dots} gap={16} size={1} />
        <Controls showInteractive={false} position="bottom-right" />
        <div className="nodrag nopan absolute right-2 top-2 z-10">
          <FullscreenGraphButton
            isFullscreen={isFullscreen}
            onToggle={toggleFullscreen}
          />
        </div>
      </ReactFlow>
    </div>
  );
}

function buildGraph(
  placed: TransformGraphLayout,
  onNodeClick: ((id: string) => void) | undefined,
  translate: ReturnType<typeof useI18n>["t"],
): { nodes: TransformRFNode[]; edges: TransformRFEdge[] } {
  const nodes: TransformRFNode[] = placed.nodes.map((p) => ({
    id: p.node.id,
    type: "transform",
    position: { x: p.x, y: p.y },
    // Fixed width/height make React Flow render the node at exactly the
    // box the layout reserved; the renderer fills it with h-full w-full.
    width: p.width,
    height: p.height,
    data: {
      id: p.node.id,
      displayName: p.node.display_name,
      kind: p.node.kind,
      scheduleCron: p.node.schedule_cron,
      archivedAt: p.node.archived_at,
      hasOutput: p.node.output_asset_id != null,
      onClick: onNodeClick,
    },
  }));

  const edges: TransformRFEdge[] = placed.edges.map((e) => ({
    id: e.id,
    type: "transformDependency",
    source: e.source,
    target: e.target,
    markerEnd: { type: MarkerType.ArrowClosed },
    data: {
      label: translate("via {assetKind}", { assetKind: e.viaAssetKind }),
      waypoints: e.waypoints,
      labelX: e.labelX,
      labelY: e.labelY,
    },
  }));

  return { nodes, edges };
}

/** Draws the dagre route: from the source handle, through the
 * interior waypoints (label position and long-edge dummies), into the
 * target handle. The label sits in the box dagre reserved for it. */
const TransformDependencyEdge = memo(function TransformDependencyEdgeInner({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  data,
  markerEnd,
}: EdgeProps<TransformRFEdge>) {
  const path = smoothEdgePath([
    { x: sourceX, y: sourceY },
    ...(data?.waypoints ?? []),
    { x: targetX, y: targetY },
  ]);
  return (
    <>
      <BaseEdge
        id={id}
        path={path}
        markerEnd={markerEnd}
        style={{
          stroke: "var(--muted-foreground, #6b7280)",
          strokeOpacity: 0.55,
        }}
      />
      {data && (
        <EdgeLabelRenderer>
          <div
            className="nodrag nopan bg-background text-muted-foreground pointer-events-auto absolute truncate rounded px-1 text-center text-caption"
            style={{
              width: EDGE_LABEL_WIDTH,
              height: EDGE_LABEL_HEIGHT,
              lineHeight: `${EDGE_LABEL_HEIGHT}px`,
              transform: `translate(-50%, -50%) translate(${data.labelX}px, ${data.labelY}px)`,
            }}
            title={data.label}
            data-testid="transform-graph-edge-label"
          >
            {data.label}
          </div>
        </EdgeLabelRenderer>
      )}
    </>
  );
});

const TransformFlowNode = memo(function TransformFlowNodeInner({
  data,
}: NodeProps<TransformRFNode>) {
  const { t: i18nT, rich: i18nRich } = useI18n();
  const isArchived = data.archivedAt != null;
  const baseCls = [
    "flex h-full w-full flex-col overflow-hidden rounded-md border text-xs shadow-sm",
    isArchived
      ? "bg-muted text-muted-foreground border-dashed"
      : "bg-card text-card-foreground border-border",
  ].join(" ");

  const handleClick = () => {
    if (data.onClick) data.onClick(data.id);
  };

  // Row heights come from the layout module so this box is exactly the
  // box the layout reserved; see transformNodeHeight.
  return (
    <button
      type="button"
      className={`${baseCls} text-left ${data.onClick ? "cursor-pointer hover:ring-selection-border-strong hover:ring-1" : "cursor-default"}`}
      style={{
        borderWidth: NODE_BORDER_PX,
        padding: `${NODE_PADDING_Y_PX}px ${NODE_PADDING_X_PX}px`,
        rowGap: NODE_ROW_GAP_PX,
      }}
      onClick={data.onClick ? handleClick : undefined}
      title={data.displayName}
      data-testid="transform-graph-node"
      data-transform-id={data.id}
    >
      <Handle type="target" position={Position.Left} />
      <div
        className="flex shrink-0 items-center gap-1"
        style={{ height: NODE_BADGE_ROW_PX }}
      >
        <span
          className="rounded bg-secondary px-1 text-caption font-medium uppercase leading-4"
          aria-label={i18nT("kind: {value0}", { value0: data.kind })}
        >
          {data.kind}
        </span>
        {isArchived && (
          <span className="rounded bg-amber-100 px-1 text-caption font-medium uppercase leading-4 text-amber-800 dark:bg-amber-900/40 dark:text-amber-300">
            {i18nRich("archived")}
          </span>
        )}
      </div>
      <div
        className="shrink-0 overflow-hidden break-words font-medium"
        style={{
          height: NODE_NAME_LINE_PX * NODE_NAME_MAX_LINES,
          lineHeight: `${NODE_NAME_LINE_PX}px`,
          display: "-webkit-box",
          WebkitBoxOrient: "vertical",
          WebkitLineClamp: NODE_NAME_MAX_LINES,
        }}
      >
        {data.displayName}
      </div>
      {data.scheduleCron && (
        <NodeMetaRow className="text-muted-foreground">
          ⏱ {data.scheduleCron}
        </NodeMetaRow>
      )}
      {!data.hasOutput && (
        <NodeMetaRow className="text-amber-600 dark:text-amber-400">
          {i18nRich("not yet materialized")}
        </NodeMetaRow>
      )}
      <Handle type="source" position={Position.Right} />
    </button>
  );
});

const nodeTypes = { transform: TransformFlowNode };
const edgeTypes = { transformDependency: TransformDependencyEdge };
