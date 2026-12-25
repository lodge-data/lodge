import { Handle, Position, type NodeProps } from "@xyflow/react";
import { IconChevronDown, IconChevronRight, IconStack2 } from "@tabler/icons-react";
import { memo, type MouseEvent } from "react";
import { CompactIconButton } from "@/components/ui/compact-icon-button";
import { CanvasNode, hueColor } from "@/modules/canvas";
import { AssetAvatar } from "@/modules/workspace/AssetAvatar";
import { getAssetKindMeta } from "@/modules/workspace/assetKindMeta";
import { defineText, useI18n } from "@/lib/i18n";
import { assetKindHue } from "./lineageHue";
import {
  lineageNodeKey,
  lineageNodeLabel,
  NODE_WIDTH,
  PIPELINE_HEADER_HEIGHT,
  type LineageCopiesData,
  type LineageNodeData,
  type LineageOthersData,
  type LineagePipelineData,
  type LineageRFNode,
} from "./AssetLineageGraphModel";

type FoldKind = "pipeline" | "copies" | "others";

const FOLD_LABELS = {
  pipeline: {
    expand: defineText("Show pipeline steps"),
    collapse: defineText("Collapse pipeline"),
  },
  copies: {
    expand: defineText("Show each copy"),
    collapse: defineText("Fold copies into one"),
  },
  others: {
    expand: defineText("Show the other inputs"),
    collapse: defineText("Fold the other inputs into one"),
  },
} as const;

/** Folds a node's members (a pipeline's steps, an asset's copies) into it, or shows them. */
export function FoldToggleButton({
  nodeKey,
  kind,
  fold,
}: {
  nodeKey: string;
  kind: FoldKind;
  fold: LineagePipelineData | LineageCopiesData | LineageOthersData;
}) {
  const { t: i18nT } = useI18n();
  const labels = FOLD_LABELS[kind];
  const Icon = fold.collapsed ? IconChevronRight : IconChevronDown;
  return (
    <CompactIconButton
      label={i18nT(fold.collapsed ? labels.expand : labels.collapse)}
      className="nodrag nopan h-5 w-5"
      data-testid={`lineage-${kind}-toggle-${nodeKey}`}
      aria-expanded={!fold.collapsed}
      onClick={(event: MouseEvent) => {
        event.stopPropagation();
        fold.onToggle?.(nodeKey);
      }}
    >
      <Icon className="h-3.5 w-3.5" />
    </CompactIconButton>
  );
}

/** How many members a folded node holds. */
export function FoldCount({ kind, count }: { kind: FoldKind; count: number }) {
  const { t: i18nT } = useI18n();
  return (
    <span className="text-muted-foreground text-caption">
      {kind === "pipeline"
        ? i18nT("{count, plural, one {# step} other {# steps}}", { count })
        : kind === "copies"
          ? i18nT("{count, plural, one {# copy} other {# copies}}", { count })
          : i18nT("{count, plural, =0 {nothing further upstream} one {and # further upstream} other {and # further upstream}}", { count })}
    </span>
  );
}

/** An expanded pipeline: a box around the steps it ran, named in its header. */
export const LineagePipelineGroupNode = memo(function LineagePipelineGroupNodeInner({
  data,
}: NodeProps<LineageRFNode>) {
  // A group node exists only for a pipeline that ran steps in this graph.
  const pipeline = data.pipeline!;
  const key = lineageNodeKey(data.kind, data.id);
  const label = lineageNodeLabel(data);
  const hue = hueColor(assetKindHue(data.kind) ?? undefined) ?? "var(--border)";
  const edge =
    data.isOrigin || data.isFocused
      ? "var(--foreground)"
      : `color-mix(in oklab, ${hue} 45%, var(--border))`;
  return (
    <div
      className="h-full w-full rounded-[3px] border border-l-[3px]"
      style={{
        borderTopColor: edge,
        borderRightColor: edge,
        borderBottomColor: edge,
        borderLeftColor: hue,
        background: `color-mix(in oklab, ${hue} 7%, transparent)`,
      }}
      data-testid={`lineage-pipeline-group-${data.kind}-${data.id}`}
    >
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <div
        className="flex min-w-0 items-center gap-1.5 px-2"
        style={{ height: PIPELINE_HEADER_HEIGHT }}
      >
        <PipelineHeaderIdentity data={data} label={label} />
        <FoldCount kind="pipeline" count={pipeline.memberKeys.length} />
        <FoldToggleButton nodeKey={key} kind="pipeline" fold={pipeline} />
      </div>
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </div>
  );
});

function PipelineHeaderIdentity({
  data,
  label,
}: {
  data: LineageNodeData;
  label: string;
}) {
  const meta = getAssetKindMeta(data.kind);
  return (
    <button
      type="button"
      className="nodrag flex min-w-0 flex-1 items-center gap-1.5 text-left"
      onClick={() => data.onFocusNode?.(lineageNodeKey(data.kind, data.id))}
      title={label}
    >
      <AssetAvatar avatarUrl={data.avatarUrl} Icon={meta.Icon} size={14} alt={label} />
      <span className="truncate text-xs font-semibold">{label}</span>
    </button>
  );
}

/** The inputs off the followed path, as one node the reader opens. */
export function OtherInputsNode({
  data,
  others,
  height,
}: {
  data: LineageNodeData;
  others: LineageOthersData;
  height: number | undefined;
}) {
  const { t: i18nT } = useI18n();
  const key = lineageNodeKey(data.kind, data.id);
  const title = i18nT("{count, plural, one {+# other input} other {+# other inputs}}", {
    count: others.memberKeys.length,
  });
  return (
    <>
      <Handle type="target" position={Position.Left} isConnectable={false} />
      <CanvasNode
        railColor="var(--border)"
        eyebrow={i18nT("Not on this trail")}
        title={title}
        title_={title}
        wrapTitle
        icon={<IconStack2 size={14} aria-hidden />}
        subtitle={<FoldCount kind="others" count={others.upstreamCount} />}
        badge={<FoldToggleButton nodeKey={key} kind="others" fold={others} />}
        nestsControls
        muted
        onClick={() => others.onToggle?.(key)}
        style={{ width: NODE_WIDTH, minHeight: height }}
        data-testid={`lineage-other-inputs-${data.kind}-${data.id}`}
        ariaLabel={title}
      />
      <Handle type="source" position={Position.Right} isConnectable={false} />
    </>
  );
}
