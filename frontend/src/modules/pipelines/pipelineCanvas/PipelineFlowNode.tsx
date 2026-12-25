import { concreteOutputPreview } from "./graphOutputs";
import { Handle, Position, type NodeProps } from "@xyflow/react";
import {
  IconArrowRight,
  IconPlayerPlay,
  IconSparkles,
  IconLoader2,
} from "@tabler/icons-react";
import { memo } from "react";

import { cn } from "@/lib/utils";
import { CanvasNode, hueColor } from "@/modules/canvas";
import {
  Tooltip,
  TooltipContent,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import {
  ConversationLogo,
  DataTableLogo,
  DocumentLogo,
  EntityLogo,
  FileLogo,
  PrimitiveBundleLogo,
} from "@/modules/workspace/runtimeLogos";

import { AgentTaskLogo, FunctionLogo } from "../pipelineStepLogos";

import type {
  ManagedPipelineGraphNode,
  ManagedPipelineRunNodeRead,
} from "../api";
import {
  isOperatorVisiblePipelineOutput,
  outputAssetLabel,
  outputHref,
} from "../managedPipelineUi";
import { PipelineNodeTypeLogo } from "../PipelineNodeRuntimeLogo";
import { defineSourceText, useI18n } from "@/lib/i18n";
import type { TestOutputPreview } from "../PipelineOutputPreviewDialog";
import {} from "../pipelineOutputPreviews";

import {
  concreteOutputAssets,
  designNodeStatus,
  nodeTypeDisplayLabel,
  nodeTypeHue,
  outputPillLabel,
} from "./graphModel";
import { canvasStatusFor } from "./canvasStatus";
import type { PipelineRFNode } from "./types";
import { StartConditionsNode } from "./StartConditionsNode";
import { LiveSourceLine } from "./LiveSourceLine";

export const PipelineFlowNode = memo(function PipelineFlowNodeInner({
  data,
}: NodeProps<PipelineRFNode>) {
  const { t: i18nT } = useI18n();
  const {
    projectId,
    node,
    graphNode,
    runNode,
    nodeTypeDefinition,
    connectorType,
    transformOperationKind,
    inputLabels,
    outputLabels,
    onSelect,
    onRunNode,
    onRunFromNode,
    onOpenOutputPreview,
  } = data;
  if (data.trigger) return <StartConditionsNode data={data} />;
  const status = runNode?.status ?? designNodeStatus(node);
  const declaredOutput = graphNode?.declared_output ?? null;
  const declaredInputs = graphNode?.declared_inputs ?? [];
  const dispatchMode =
    typeof node.config?.dispatch_mode === "string"
      ? node.config.dispatch_mode
      : null;

  return (
    <CanvasNode
      // The rail says what the step is; the shell tints the border for run
      // states an operator needs to spot mid-scan.
      railColor={hueColor(nodeTypeHue(node.node_type, connectorType))}
      eyebrow={
        <>
          {nodeTypeDisplayLabel(
            node,
            connectorType,
            transformOperationKind,
            nodeTypeDefinition,
          )}
          {dispatchMode ? i18nT("· {value0}", { value0: dispatchMode }) : ""}
        </>
      }
      title={node.display_name || node.node_key}
      title_={node.display_name || node.node_key}
      icon={
        <span className="inline-flex h-7 w-7 shrink-0 items-center justify-center rounded-[2px] border border-border bg-background text-muted-foreground">
          <PipelineNodeTypeLogo
            nodeTypeDefinition={nodeTypeDefinition}
            connectorType={connectorType}
            className="h-3.5 w-3.5"
          />
        </span>
      }
      status={canvasStatusFor(status)}
      statusLabel={status}
      width={320}
      nestsControls
      onClick={() => onSelect(node)}
      className={cn("group overflow-visible", !node.enabled && "opacity-60")}
      data-testid="pipeline-canvas-node"
      data-node-key={node.node_key}
    >
      {(onRunNode || onRunFromNode) && (
        <div className="absolute -top-3 right-2 z-40 hidden items-center gap-1 rounded-md border border-border bg-background p-0.5 shadow-sm group-hover:flex group-focus-within:flex">
          {onRunNode ? (
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  aria-label={i18nT("Run this node")}
                  className="inline-flex h-6 w-6 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
                  onPointerDown={(event) => event.stopPropagation()}
                  onClick={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    onRunNode(node);
                  }}
                >
                  <IconPlayerPlay className="h-3.5 w-3.5" />
                </button>
              </TooltipTrigger>
              <TooltipContent>{i18nT("Run this node")}</TooltipContent>
            </Tooltip>
          ) : null}
          {onRunFromNode ? (
            <Tooltip>
              <TooltipTrigger asChild>
                <button
                  type="button"
                  aria-label={i18nT("Run from here")}
                  className="inline-flex h-6 w-6 items-center justify-center rounded text-muted-foreground hover:bg-muted hover:text-foreground"
                  onPointerDown={(event) => event.stopPropagation()}
                  onClick={(event) => {
                    event.preventDefault();
                    event.stopPropagation();
                    onRunFromNode(node);
                  }}
                >
                  <IconArrowRight className="h-3.5 w-3.5" />
                </button>
              </TooltipTrigger>
              <TooltipContent>{i18nT("Run from here")}</TooltipContent>
            </Tooltip>
          ) : null}
        </div>
      )}
      <Handle
        type="target"
        position={Position.Left}
        title={i18nT("Connect input")}
        style={{ zIndex: 30 }}
      />
      {status === "running" ? (
        <div
          // No rule of its own: the slot block below draws the single
          // separator, and two hairlines a row apart read as a mistake.
          className="mb-2 flex items-center gap-1.5 text-caption font-medium text-primary"
          data-testid="pipeline-node-running-phase"
        >
          <IconLoader2 className="h-3 w-3 shrink-0 animate-spin" aria-hidden />
          <span className="truncate">
            {typeof runNode?.counts?.phase_label === "string" &&
            runNode.counts.phase_label.trim()
              ? runNode.counts.phase_label
              : i18nT("Running")}
          </span>
        </div>
      ) : null}

      <LiveSourceLine counts={runNode?.counts} />
      <div className="space-y-1 border-t border-border/60 pt-2">
        <SlotRow
          label={defineSourceText("Inputs")}
          empty="No upstream input"
          values={
            inputLabels.length > 0
              ? inputLabels
              : declaredInputs.map(
                  (input) =>
                    input.display_name ?? input.role ?? input.asset_kind,
                )
          }
        />
        <SlotRow
          label={defineSourceText("Output")}
          empty="Output set after run"
          values={
            outputLabels.length > 0
              ? outputLabels
              : declaredOutput
                ? [
                    declaredOutput.display_name ??
                      (declaredOutput.asset_id
                        ? declaredOutput.asset_kind
                        : `${declaredOutput.asset_kind} set`),
                  ]
                : []
          }
        />
      </div>
      <OutputEdgePill
        projectId={projectId}
        declaredOutput={declaredOutput}
        graphNode={graphNode}
        runNode={runNode}
        onOpenPreview={onOpenOutputPreview}
      />
      <Handle
        type="source"
        position={Position.Right}
        title={i18nT("Connect output")}
        style={{ zIndex: 30 }}
      />
    </CanvasNode>
  );
});

function OutputEdgePill({
  projectId,
  declaredOutput,
  graphNode,
  runNode,
  onOpenPreview,
}: {
  projectId: string;
  declaredOutput: ManagedPipelineGraphNode["declared_output"];
  graphNode: ManagedPipelineGraphNode | null;
  runNode: ManagedPipelineRunNodeRead | null;
  onOpenPreview?: (output: TestOutputPreview) => void;
}) {
  const outputAssets = concreteOutputAssets(runNode, graphNode);
  const firstOutput = outputAssets[0];
  const declaredOutputVisible =
    declaredOutput !== null &&
    isOperatorVisiblePipelineOutput(
      declaredOutput as unknown as Record<string, unknown>,
    );
  const assetKind =
    (typeof firstOutput?.asset_kind === "string" && firstOutput.asset_kind) ||
    (declaredOutputVisible ? declaredOutput?.asset_kind : "") ||
    "";
  if (!assetKind) return null;

  const concreteLabel = firstOutput
    ? outputAssetLabel(firstOutput).replace(/^DataTable: /, "")
    : null;
  const label =
    concreteLabel ||
    (declaredOutput
      ? outputPillLabel(declaredOutput.asset_kind, declaredOutput.asset_id)
      : defineSourceText("Output"));
  const suffix = outputAssets.length > 1 ? ` +${outputAssets.length - 1}` : "";
  const title =
    firstOutput && outputAssets.length > 1
      ? outputAssets.map((asset) => outputAssetLabel(asset)).join(", ")
      : firstOutput
        ? outputAssetLabel(firstOutput)
        : declaredOutput?.display_name
          ? `${label}: ${declaredOutput.display_name}`
          : label;
  const href = firstOutput ? outputHref(projectId, firstOutput) : null;
  const preview = firstOutput
    ? concreteOutputPreview(firstOutput, projectId, runNode, graphNode)
    : null;
  // Sits inside the shell rather than straddling its bottom edge: a pill hung
  // outside the border collides with whatever node is beneath it once the
  // graph gets dense, and reads as a sticker stuck on rather than part of the
  // panel.
  const className =
    "mt-2 inline-flex max-w-full items-center gap-1 rounded-full border selection-tint px-2 py-0.5 text-caption font-medium text-foreground";
  const content = (
    <>
      <AssetKindIcon assetKind={assetKind} />
      <span className="truncate">
        {label}
        {suffix}
      </span>
    </>
  );
  if (preview && onOpenPreview) {
    return (
      <button
        type="button"
        className={cn(className, "hover:selection-glass")}
        title={title}
        onClick={(event) => {
          event.preventDefault();
          event.stopPropagation();
          onOpenPreview(preview);
        }}
      >
        {content}
      </button>
    );
  }
  if (href) {
    return (
      <a
        className={cn(className, "hover:selection-glass")}
        href={href}
        target="_blank"
        rel="noreferrer"
        title={title}
        onClick={(event) => event.stopPropagation()}
      >
        {content}
      </a>
    );
  }
  return (
    <span className={className} title={title} aria-hidden>
      {content}
    </span>
  );
}

function AssetKindIcon({ assetKind }: { assetKind: string }) {
  const className = "h-3 w-3 shrink-0";
  switch (assetKind) {
    case "datatable":
      return <DataTableLogo className={className} aria-hidden />;
    case "primitive_asset_bundle":
      return <PrimitiveBundleLogo className={className} aria-hidden />;
    case "document":
    case "documents":
      return <DocumentLogo className={className} aria-hidden />;
    case "file":
      return <FileLogo className={className} aria-hidden />;
    case "tabular_ontology_mapping":
    case "ontology_projection_run":
    case "entity_resolution":
      return <EntityLogo className={className} aria-hidden />;
    case "conversation":
      return <ConversationLogo className={className} aria-hidden />;
    case "workflow_agent_task_run":
      return <AgentTaskLogo className={className} aria-hidden />;
    case "function_run":
      return <FunctionLogo className={className} aria-hidden />;
    default:
      return <IconSparkles className={className} aria-hidden />;
  }
}

function SlotRow({
  label,
  values,
  empty,
}: {
  label: string;
  values: string[];
  empty: string;
}) {
  const visibleValues = uniqueStrings(values);
  const wired = visibleValues.length > 0;
  const text = wired ? visibleValues.join(", ") : empty;
  return (
    <div className="flex items-baseline gap-2">
      <span className="canvas-node-slot-label">{label}</span>
      <span
        className="canvas-node-slot-value truncate"
        data-placeholder={wired ? undefined : "true"}
        title={text}
      >
        {text}
      </span>
    </div>
  );
}

function uniqueStrings(values: string[]): string[] {
  const seen = new Set<string>();
  const unique: string[] = [];
  for (const value of values) {
    const trimmed = value.trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    unique.push(trimmed);
  }
  return unique;
}
