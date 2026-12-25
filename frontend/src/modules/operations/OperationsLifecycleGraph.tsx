import { memo, useMemo } from "react";
import { Handle, Position, ReactFlow, type NodeProps } from "@xyflow/react";

import {
  CanvasSheet,
  canvasSurfaceClass,
  canvasSurfaceProps,
} from "@/modules/canvas";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { defineText, useI18n, type LocalizedText } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import {
  buildLifecycleGraph,
  type LifecycleGraphFocus,
  type LifecycleGraphNode,
} from "./operationsLifecycleGraphModel";
import type { OperationalModel, RuntimeObject } from "./types";

export function OperationsLifecycleGraph({
  model,
  entityType,
  objects,
  focus,
  onFocus,
}: {
  model: OperationalModel | null;
  entityType: string | null;
  objects: RuntimeObject[];
  focus: LifecycleGraphFocus | null;
  onFocus: (focus: LifecycleGraphFocus) => void;
}) {
  const graph = useMemo(
    () => buildLifecycleGraph(model, entityType, objects, focus, onFocus),
    [entityType, focus, model, objects, onFocus],
  );
  if (!graph.nodes.length) {
    return (
      <div className="flex h-full items-center justify-center text-xs text-muted-foreground">
        No lifecycle actions are configured for this object type.
      </div>
    );
  }
  return (
    <div
      className={canvasSurfaceClass({
        className: "relative h-full overflow-hidden",
      })}
      {...canvasSurfaceProps(false)}
    >
      <ReactFlow
        nodes={graph.nodes}
        edges={graph.edges}
        nodeTypes={nodeTypes}
        fitView
        fitViewOptions={{ padding: 0.2 }}
        minZoom={0.05}
        maxZoom={1.6}
        nodesConnectable={false}
        nodesDraggable={false}
        proOptions={{ hideAttribution: true }}
        onPaneClick={() => undefined}
      >
        <CanvasSheet />
      </ReactFlow>
    </div>
  );
}

const ACTIVITY_LABELS: Record<string, LocalizedText> = {
  pending_approval: defineText("{count} awaiting approval"),
  pending_output_review: defineText("{count} awaiting output review"),
  executing: defineText("{count} running"),
  approved: defineText("{count} ready to run"),
  draft: defineText("{count} draft"),
};

const LifecycleNode = memo(function LifecycleNode({
  data,
}: NodeProps<LifecycleGraphNode>) {
  const { t } = useI18n();
  const action = data.kind === "action";
  const activityLabel = Object.entries(ACTIVITY_LABELS)
    .flatMap(([status, label]) => {
      const count = data.activity.find((item) => item.status === status)?.count;
      return count ? [t(label, { count })] : [];
    })
    .join(" · ");
  return (
    <Tooltip>
      <TooltipTrigger asChild>
        <button
          type="button"
          aria-label={`${data.label} · ${activityLabel || data.detail}`}
          onClick={() => data.onSelect({ kind: data.kind, name: data.name })}
          className={cn(
            "relative h-[68px] border bg-background px-3 py-2 text-left shadow-sm",
            action ? "w-[210px] border-l-4 border-l-violet-500" : "w-[190px]",
            data.selected
              ? "selection-glass"
              : "border-border",
          )}
          style={
            !action && data.color
              ? { borderLeftWidth: 4, borderLeftColor: data.color }
              : undefined
          }
        >
          <Handle type="target" position={Position.Left} />
          <Handle type="source" position={Position.Right} />
          <span className="block truncate text-caption font-medium uppercase tracking-wide text-muted-foreground">
            {action ? "Action" : data.terminal ? "Terminal state" : "State"}
          </span>
          <span className="mt-0.5 block truncate text-sm font-semibold">
            {data.label}
          </span>
          <span className="block truncate text-caption text-muted-foreground">
            {activityLabel || data.detail}
          </span>
        </button>
      </TooltipTrigger>
      <TooltipContent>{activityLabel || data.detail}</TooltipContent>
    </Tooltip>
  );
});

const nodeTypes = { lifecycle: LifecycleNode };
