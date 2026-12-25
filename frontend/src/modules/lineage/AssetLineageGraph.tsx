import {
  BaseEdge,
  EdgeLabelRenderer,
  Handle,
  Position,
  ReactFlow,
  applyNodeChanges,
  getBezierPath,
  type EdgeProps,
  type NodeChange,
  type NodeProps,
  type OnNodeDrag,
} from "@xyflow/react";
import {
  CanvasNode,
  CanvasSheet,
  canvasSurfaceClass,
  canvasSurfaceProps,
  hueColor,
} from "@/modules/canvas";
import { AssetAvatar } from "@/modules/workspace/AssetAvatar";
import { assetKindHue } from "./lineageHue";
import {
  memo,
  useCallback,
  useEffect,
  useMemo,
  useRef,
  useState,
  type MouseEvent,
} from "react";
import { MultiSelectPopover } from "@/components/ui/multi-select-popover";
import { FullscreenGraphButton } from "@/components/ui/fullscreen-graph-button";
import { useFullscreenTarget } from "@/hooks/useFullscreenTarget";
import { cn } from "@/lib/utils";
import type { AssetKind } from "@/modules/workspace/api";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import type { LineageEdge, LineageResponse } from "./api";
import {
  decorateLineageGraph,
  layoutLineageGraph,
  lineageKindOptions,
  lineageNodeLabel,
  lineageNodeKey,
  NODE_WIDTH,
  type LineageNodeData,
  type LineageRFEdge,
  type LineageRFNode,
} from "./AssetLineageGraphModel";
import { defineSourceText, useI18n } from "@/lib/i18n";
import {
  FoldCount,
  FoldToggleButton,
  LineagePipelineGroupNode,
  OtherInputsNode,
} from "./LineagePipelineNodes";

interface AssetLineageGraphProps {
  originKind: AssetKind;
  originId: string;
  upstream: LineageResponse;
  downstream: LineageResponse;
  className?: string;
  focusedNodeKey?: string;
  onFocusNode?: (nodeKey: string) => void;
  selectedEdgeId?: string | null;
  onFocusEdge?: (edge: LineageEdge) => void;
  /** Label each node nothing in the graph feeds as an original source. */
  markOriginalSources?: boolean;
  /**
   * How the graph is first fit to view: the margin around it, as a share of
   * the pane, and the smallest zoom the fit may use. Below that zoom the graph
   * stays readable and the reader pans to see the rest.
   */
  fit?: { padding: number; minZoom?: number };
  /** Assets on the path being followed; every other input folds into a
   *  "+N other inputs" node on the asset it feeds. */
  followedKeys?: ReadonlySet<string>;
}

const DEFAULT_FIT = { padding: 0.2 };

export function AssetLineageGraph({
  originKind,
  originId,
  upstream,
  downstream,
  className,
  focusedNodeKey,
  onFocusNode,
  selectedEdgeId,
  onFocusEdge,
  markOriginalSources = false,
  fit = DEFAULT_FIT,
  followedKeys,
}: AssetLineageGraphProps) {
  const { t: i18nT } = useI18n();
  const availableKindOptions = useMemo(
    () => lineageKindOptions(originKind, originId, upstream, downstream, i18nT),
    [originKind, originId, upstream, downstream, i18nT],
  );
  const [assetKindFilters, setAssetKindFilters] = useState<AssetKind[]>([]);
  const availableKindValues = useMemo(
    () => new Set(availableKindOptions.map((option) => option.value)),
    [availableKindOptions],
  );
  const activeAssetKindFilters = useMemo(
    () => assetKindFilters.filter((kind) => availableKindValues.has(kind)),
    [assetKindFilters, availableKindValues],
  );

  const [collapsedPipelineKeys, setCollapsedPipelineKeys] = useState<
    ReadonlySet<string>
  >(() => new Set());
  const togglePipeline = useCallback((nodeKey: string) => {
    setCollapsedPipelineKeys((current) => {
      const next = new Set(current);
      if (!next.delete(nodeKey)) next.add(nodeKey);
      return next;
    });
  }, []);

  const [expandedCopyKeys, setExpandedCopyKeys] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const toggleCopies = useCallback((nodeKey: string) => {
    setExpandedCopyKeys((current) => {
      const next = new Set(current);
      if (!next.delete(nodeKey)) next.add(nodeKey);
      return next;
    });
  }, []);

  const [openedOtherKeys, setOpenedOtherKeys] = useState<ReadonlySet<string>>(
    () => new Set(),
  );
  const toggleOthers = useCallback((nodeKey: string) => {
    setOpenedOtherKeys((current) => {
      const next = new Set(current);
      if (!next.delete(nodeKey)) next.add(nodeKey);
      return next;
    });
  }, []);

  // Layout depends on the data and what is folded, never on the selection, so
  // focusing a node restyles the graph without running dagre again.
  const layout = useMemo(
    () =>
      layoutLineageGraph({
        originKind,
        originId,
        upstream,
        downstream,
        assetKindFilters: activeAssetKindFilters,
        collapsedPipelineKeys,
        expandedCopyKeys,
        markOriginalSources,
        followedKeys,
        openedOtherKeys,
      }),
    [
      originKind,
      originId,
      upstream,
      downstream,
      activeAssetKindFilters,
      collapsedPipelineKeys,
      expandedCopyKeys,
      markOriginalSources,
      followedKeys,
      openedOtherKeys,
    ],
  );
  const { nodes: layoutNodes, edges } = useMemo(
    () =>
      decorateLineageGraph(layout, {
        focusedNodeKey,
        selectedEdgeId,
        onFocusNode,
        onTogglePipeline: togglePipeline,
        onToggleCopies: toggleCopies,
        onToggleOthers: toggleOthers,
      }),
    [
      layout,
      focusedNodeKey,
      selectedEdgeId,
      onFocusNode,
      togglePipeline,
      toggleCopies,
      toggleOthers,
    ],
  );
  const [manualPositions, setManualPositions] = useState<
    Record<string, { x: number; y: number }>
  >({});
  const nodes = useMemo(
    () =>
      layoutNodes.map((node) => {
        const position = manualPositions[node.id];
        return position ? { ...node, position } : node;
      }),
    [layoutNodes, manualPositions],
  );
  const [flowNodes, setFlowNodes] = useState<LineageRFNode[]>(nodes);
  const draggingRef = useRef(false);
  const {
    ref: graphRef,
    isFullscreen,
    toggleFullscreen,
  } = useFullscreenTarget<HTMLDivElement>();

  useEffect(() => {
    if (draggingRef.current) return;
    // Keep React Flow's live drag state in sync when the lineage data changes.
    setFlowNodes(nodes);
  }, [nodes]);

  const movedNodeCount = useMemo(
    () =>
      layoutNodes.reduce(
        (count, node) => count + (manualPositions[node.id] ? 1 : 0),
        0,
      ),
    [layoutNodes, manualPositions],
  );
  const handleNodesChange = useCallback(
    (changes: NodeChange<LineageRFNode>[]) => {
      setFlowNodes((current) => applyNodeChanges(changes, current));
    },
    [],
  );
  const handleNodeDragStop = useCallback<OnNodeDrag<LineageRFNode>>(
    (_event, node) => {
      draggingRef.current = false;
      setManualPositions((current) => ({
        ...current,
        [node.id]: { x: node.position.x, y: node.position.y },
      }));
    },
    [],
  );
  const resetLayout = useCallback(() => {
    setManualPositions({});
    setFlowNodes(layoutNodes);
  }, [layoutNodes]);
  const handleEdgeClick = useCallback(
    (_event: MouseEvent, edge: LineageRFEdge) => {
      if (edge.data) onFocusEdge?.(edge.data.edge);
    },
    [onFocusEdge],
  );
  const handleNodeDoubleClick = useCallback(
    (_event: MouseEvent, node: LineageRFNode) => {
      if (!node.data.accessible || !node.data.projectId) return;
      const href = getAssetKindMeta(node.data.kind).detailPath(
        node.data.projectId,
        node.data.id,
      );
      window.open(href, "_blank", "noopener,noreferrer");
    },
    [],
  );

  const showMinimap = flowNodes.length > 40;

  return (
    <div
      ref={graphRef}
      className={canvasSurfaceClass({
        className: cn(
          "border-border relative rounded-[3px] border",
          className ?? "h-[clamp(480px,65dvh,800px)] min-h-[480px] w-full",
          isFullscreen && "!h-screen !w-screen rounded-none",
        ),
      })}
      {...canvasSurfaceProps(false)}
      data-testid="asset-lineage-graph"
      data-fullscreen={isFullscreen ? "true" : undefined}
    >
      <ReactFlow
        nodes={flowNodes}
        edges={edges}
        nodeTypes={nodeTypes}
        edgeTypes={edgeTypes}
        onEdgeClick={handleEdgeClick}
        onNodeDoubleClick={handleNodeDoubleClick}
        onNodesChange={handleNodesChange}
        onNodeDragStart={() => {
          draggingRef.current = true;
        }}
        onNodeDragStop={handleNodeDragStop}
        nodesDraggable
        nodesConnectable={false}
        fitView
        fitViewOptions={fit}
        onlyRenderVisibleElements={false}
        minZoom={0.05}
        maxZoom={2.5}
        proOptions={{ hideAttribution: true }}
      >
        <CanvasSheet
          minimapNodeColor={
            showMinimap
              ? (node) => {
                  const data = node.data as LineageNodeData;
                  if (!data.accessible) return "var(--muted)";
                  return (
                    hueColor(assetKindHue(data.kind) ?? undefined) ??
                    "var(--canvas-tone-neutral)"
                  );
                }
              : undefined
          }
        />
        <div className="nodrag nopan absolute left-2 top-2 z-10">
          <MultiSelectPopover
            options={availableKindOptions}
            selected={activeAssetKindFilters}
            onChange={(next) => setAssetKindFilters(next as AssetKind[])}
            allLabel={defineSourceText("All asset types")}
            searchPlaceholder={defineSourceText("Search asset types...")}
            emptyMessage={defineSourceText("No asset types")}
            triggerClassName="h-7 w-52 bg-background/95 shadow-sm"
            ariaLabel={defineSourceText("Filter lineage graph by asset type")}
          />
        </div>
        <div className="nodrag nopan absolute right-2 top-2 z-10 flex items-center gap-1">
          {movedNodeCount > 0 ? (
            <button
              type="button"
              onClick={resetLayout}
              className="rounded border border-border bg-background/95 px-2 py-1 text-xs font-medium text-muted-foreground shadow-sm hover:text-foreground"
            >
              {i18nT("Reset")}
            </button>
          ) : null}
          <FullscreenGraphButton
            isFullscreen={isFullscreen}
            onToggle={toggleFullscreen}
          />
        </div>
      </ReactFlow>
    </div>
  );
}

const LineageFlowNode = memo(function LineageFlowNodeInner({
  data,
  height,
}: NodeProps<LineageRFNode>) {
  const { t: i18nT } = useI18n();
  const meta = getAssetKindMeta(data.kind);
  const Icon = meta.Icon;
  const isRedacted = !data.accessible;
  const label = lineageNodeLabel(data);
  const key = lineageNodeKey(data.kind, data.id);
  // A pipeline shown as one node: its steps are folded into it.
  const collapsedPipeline = data.pipeline?.collapsed ? data.pipeline : undefined;
  const copies = data.copies;
  const others = data.others;
  if (others?.collapsed) return <OtherInputsNode data={data} others={others} height={height} />;

  return (
    <>
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <CanvasNode
        // The rail says what kind of asset this is, using the same hue the
        // kind carries everywhere else in Lodge. The origin and the focused
        // node stay findable through the ring and the widened rail.
        railColor={hueColor(assetKindHue(data.kind) ?? undefined)}
        eyebrow={
          data.isOrigin
            ? i18nT("Origin")
            : data.isFocused
              ? i18nT("Selected")
              : data.isOriginalSource
                ? i18nT("Original source")
                : i18nT(meta.displayName)
        }
        title={label}
        title_={label}
        wrapTitle
        icon={
          <AssetAvatar
            avatarUrl={data.avatarUrl}
            Icon={Icon}
            size={14}
            alt={label}
          />
        }
        subtitle={
          collapsedPipeline ? (
            <FoldCount kind="pipeline" count={collapsedPipeline.memberKeys.length} />
          ) : copies ? (
            <FoldCount kind="copies" count={copies.memberKeys.length} />
          ) : undefined
        }
        badge={
          collapsedPipeline ? (
            <FoldToggleButton nodeKey={key} kind="pipeline" fold={collapsedPipeline} />
          ) : copies ? (
            <FoldToggleButton nodeKey={key} kind="copies" fold={copies} />
          ) : others ? (
            <FoldToggleButton nodeKey={key} kind="others" fold={others} />
          ) : undefined
        }
        nestsControls={Boolean(collapsedPipeline || copies || others)}
        selected={
          data.isOrigin ||
          data.isFocused ||
          Boolean(collapsedPipeline?.containsSelection)
        }
        muted={isRedacted}
        onClick={() => data.onFocusNode?.(key)}
        style={{ width: NODE_WIDTH, minHeight: height }}
        data-testid={`lineage-node-${data.kind}-${data.id}`}
        data-accessible={isRedacted ? "false" : "true"}
        ariaLabel={
          isRedacted ? defineSourceText("Lineage neighbor in a project you cannot access") : label
        }
      />
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </>
  );
});

const nodeTypes = {
  lineage: LineageFlowNode,
  lineagePipelineGroup: LineagePipelineGroupNode,
} as const;

function LineageFlowEdge({
  id,
  sourceX,
  sourceY,
  targetX,
  targetY,
  sourcePosition,
  targetPosition,
  markerEnd,
  style,
  data,
}: EdgeProps<LineageRFEdge>) {
  const { t: i18nT } = useI18n();
  const [edgePath, labelX, labelY] = getBezierPath({
    sourceX,
    sourceY,
    sourcePosition,
    targetX,
    targetY,
    targetPosition,
  });

  return (
    <>
      <BaseEdge
        id={id}
        path={edgePath}
        markerEnd={markerEnd}
        style={style}
        interactionWidth={16}
      />
      {data?.flowing ? (
        // Dashes travel from the upstream asset to the one it feeds.
        <path d={edgePath} className="canvas-edge-flow" data-edge-flow aria-hidden />
      ) : null}
      <EdgeLabelRenderer>
        <div
          className="nodrag nopan pointer-events-none absolute rounded border border-border bg-background/95 px-1.5 py-0.5 text-caption font-medium leading-4 text-muted-foreground shadow-sm"
          style={{
            transform: `translate(-50%, -50%) translate(${labelX}px, ${labelY - 14}px)`,
          }}
        >
          {data?.label ? i18nT(data.label) : null}
        </div>
      </EdgeLabelRenderer>
    </>
  );
}

const edgeTypes = {
  lineageEdge: LineageFlowEdge,
} as const;
