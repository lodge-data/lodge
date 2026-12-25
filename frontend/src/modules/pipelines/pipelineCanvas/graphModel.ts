import { graphlib, layout } from "@dagrejs/dagre";
import { MarkerType, type Edge } from "@xyflow/react";

import type {
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  ManagedPipelineRunNodeRead,
  ManagedPipelineTriggerRead,
} from "../api";
import type { AdminConnector } from "../api";
import type { TransformSummary } from "@/modules/transforms/api";
import { upstreamKeysFromPipelineNode } from "../pipelineDefinitionMutations";
import { nodeTypeLabel } from "../managedPipelineUi";
import {
  APPLY_MAPPING_NODE_KEY,
  nodeTypeDefinitionForNode,
} from "../pipelineDetailHelpers";
import type { TestOutputPreview } from "../PipelineOutputPreviewDialog";

import {
  START_CONDITION_HEIGHT,
  triggerCanvasNode,
  triggerPosition,
  triggerTargetKeys,
} from "./triggerNodes";
import { startConditionState } from "../startConditions/startConditionCopy";
import { NODE_WIDTH, NODE_HEIGHT, type PipelineRFNode } from "./types";
import { inputLabelsForNode, outputLabelsForNode } from "./graphOutputs";
import {
  defineSourceText,
  defineText,
  sourceText,
  type LocalizedText,
} from "@/lib/i18n";

export { concreteOutputAssets, outputPillLabel } from "./graphOutputs";

export function buildGraph({
  projectId,
  orderedNodes,
  triggers = [],
  triggersEnabled = true,
  graphNodesByKey,
  runNodesByKey,
  connectorsById,
  nodeTypes,
  transforms,
  onSelect,
  onSelectTrigger,
  onRunNode,
  onRunFromNode,
  onOpenOutputPreview,
  translate = sourceText,
}: {
  projectId: string;
  orderedNodes: ManagedPipelineNodeRead[];
  triggers?: ManagedPipelineTriggerRead[];
  triggersEnabled?: boolean;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  runNodesByKey: Map<string, ManagedPipelineRunNodeRead>;
  connectorsById: Map<string, AdminConnector>;
  nodeTypes: ManagedPipelineNodeTypeDefinition[];
  transforms: TransformSummary[];
  onSelect: (node: ManagedPipelineNodeRead) => void;
  onSelectTrigger?: (trigger: ManagedPipelineTriggerRead) => void;
  onRunNode?: (node: ManagedPipelineNodeRead) => void;
  onRunFromNode?: (node: ManagedPipelineNodeRead) => void;
  onOpenOutputPreview?: (output: TestOutputPreview) => void;
  translate?: (text: LocalizedText) => string;
}): { nodes: PipelineRFNode[]; edges: Edge[] } {
  const positions = layoutPositions(orderedNodes);
  const nodesByKey = new Map(orderedNodes.map((node) => [node.node_key, node]));
  const connectors = Array.from(connectorsById.values());
  const nodes: PipelineRFNode[] = orderedNodes.map((node) => ({
    id: node.node_key,
    type: "pipeline" as const,
    position: positionFromNode(node) ??
      positions.get(node.node_key) ?? { x: 0, y: 0 },
    width: NODE_WIDTH,
    height: NODE_HEIGHT,
    data: {
      projectId,
      node,
      graphNode: graphNodesByKey.get(node.node_key) ?? null,
      runNode: runNodesByKey.get(node.node_key) ?? null,
      nodeTypeDefinition: nodeTypeDefinitionForNode({
        node,
        nodeTypes,
        connectors,
        transforms,
      }),
      connectorType: connectorTypeForNode(node, connectorsById),
      transformOperationKind: operationKindForNode(node),
      inputLabels: inputLabelsForNode(
        node,
        graphNodesByKey,
        nodesByKey,
        runNodesByKey,
      ),
      outputLabels: outputLabelsForNode(node, graphNodesByKey, runNodesByKey),
      onSelect,
      onRunNode,
      onRunFromNode,
      onOpenOutputPreview,
    },
  }));

  const rootKeys = orderedNodes
    .filter((node) => (node.dependencies ?? []).length === 0)
    .map((node) => node.node_key);
  const renderedPositions = new Map(
    nodes.map((node) => [node.id, node.position]),
  );
  const leftmost = Math.min(...nodes.map((node) => node.position.x), 0);
  const edges: Edge[] = [];
  const stackStep = START_CONDITION_HEIGHT + 24;
  // Every start condition is its own node, so dragging from one edits only
  // that condition even when another starts the same steps.
  for (const [index, trigger] of triggers.entries()) {
    const targets = triggerTargetKeys(trigger, rootKeys, nodesByKey).sort();
    const targetPositions = targets
      .map((key) => renderedPositions.get(key))
      .filter((position) => position !== undefined);
    const saved = triggerPosition(trigger);
    const position = saved ?? {
      x:
        (targetPositions.length
          ? Math.min(...targetPositions.map((point) => point.x))
          : leftmost) -
        NODE_WIDTH -
        86,
      y: targetPositions.length
        ? targetPositions.reduce((sum, point) => sum + point.y, 0) /
          targetPositions.length
        : index * stackStep,
    };
    if (
      !saved ||
      nodes.some(
        (node) =>
          node.data.trigger &&
          node.position.x === position.x &&
          node.position.y === position.y,
      )
    ) {
      while (
        nodes.some(
          (node) =>
            Math.abs(node.position.x - position.x) < NODE_WIDTH + 42 &&
            position.y < node.position.y + (node.height ?? NODE_HEIGHT) + 24 &&
            position.y + stackStep > node.position.y,
        )
      )
        position.y += stackStep;
    }
    const triggerNode = triggerCanvasNode(trigger, position);
    triggerNode.data.triggersEnabled = triggersEnabled;
    triggerNode.data.connectorsById = connectorsById;
    triggerNode.data.onSelectTrigger = onSelectTrigger;
    nodes.push(triggerNode);
    const live = startConditionState(trigger, triggersEnabled) === "on";
    for (const target of targets) {
      edges.push({
        id: `${triggerNode.id}->${target}`,
        source: triggerNode.id,
        target,
        type: "smoothstep",
        markerEnd: { type: MarkerType.ArrowClosed },
        style: {
          stroke: live ? "var(--primary)" : "var(--muted-foreground)",
          strokeDasharray: live ? undefined : "4 4",
          strokeWidth: 2,
        },
      });
    }
  }
  for (const node of orderedNodes) {
    const inputKeys = new Set(upstreamKeysFromPipelineNode(node));
    for (const dep of node.dependencies ?? []) {
      const sourceNode = orderedNodes.find(
        (candidate) => candidate.node_key === dep.node_key,
      );
      if (!sourceNode) continue;
      const edgeRole = inputKeys.has(dep.node_key) ? "input" : "after";
      edges.push({
        id: `${dep.node_key}->${node.node_key}`,
        source: dep.node_key,
        target: node.node_key,
        type: "smoothstep",
        label:
          dep.required === false
            ? translate(defineText("{role} optional", { role: edgeRole }))
            : edgeRole,
        labelBgPadding: [5, 3],
        labelBgBorderRadius: 3,
        labelBgStyle: {
          fill: "var(--background, #0f1115)",
          fillOpacity: 0.9,
        },
        labelStyle: {
          fontSize: 13,
          fontWeight: 600,
          fill: "var(--foreground, #e5e7eb)",
        },
        markerEnd: { type: MarkerType.ArrowClosed },
        style: {
          stroke: edgeColor(sourceNode.node_type, dep.required !== false),
          strokeDasharray:
            dep.required === false || edgeRole === "after" ? "4 4" : undefined,
          strokeWidth: dep.required === false ? 1.5 : 2,
        },
        data: {
          dependency: dep,
        },
      });
    }
  }
  return { nodes, edges };
}

function layoutPositions(
  nodes: ManagedPipelineNodeRead[],
): Map<string, { x: number; y: number }> {
  const graph = new graphlib.Graph();
  graph.setGraph({
    rankdir: "LR",
    nodesep: 42,
    ranksep: 86,
    marginx: 24,
    marginy: 24,
  });
  graph.setDefaultEdgeLabel(() => ({}));
  for (const node of nodes) {
    graph.setNode(node.node_key, { width: NODE_WIDTH, height: NODE_HEIGHT });
  }
  for (const node of nodes) {
    for (const dep of node.dependencies ?? []) {
      if (graph.hasNode(dep.node_key))
        graph.setEdge(dep.node_key, node.node_key);
    }
  }
  layout(graph);
  const positions = new Map<string, { x: number; y: number }>();
  for (const node of nodes) {
    const pos = graph.node(node.node_key);
    if (!pos) continue;
    positions.set(node.node_key, {
      x: pos.x - NODE_WIDTH / 2,
      y: pos.y - NODE_HEIGHT / 2,
    });
  }
  return positions;
}

function positionFromNode(
  node: ManagedPipelineNodeRead,
): { x: number; y: number } | null {
  const x = node.position?.x;
  const y = node.position?.y;
  return typeof x === "number" && typeof y === "number" ? { x, y } : null;
}

// Per-color node styling: a saturated left-accent bar plus a soft tint so every
// node reads as its own colored card against the flat canvas backdrop. Tailwind
// can't build class names dynamically, so each tone is a complete literal.
const NODE_TONES: Record<string, string> = {
  cyan: "border-l-[3px] border-cyan-300 border-l-cyan-500 bg-cyan-50/70 dark:border-cyan-900/70 dark:border-l-cyan-500 dark:bg-cyan-950/25",
  orange:
    "border-l-[3px] border-orange-300 border-l-orange-500 bg-orange-50/70 dark:border-orange-900/70 dark:border-l-orange-500 dark:bg-orange-950/25",
  sky: "border-l-[3px] border-sky-300 border-l-sky-500 bg-sky-50/70 dark:border-sky-900/70 dark:border-l-sky-500 dark:bg-sky-950/25",
  violet:
    "border-l-[3px] border-violet-300 border-l-violet-500 bg-violet-50/70 dark:border-violet-900/70 dark:border-l-violet-500 dark:bg-violet-950/25",
  emerald:
    "border-l-[3px] border-emerald-300 border-l-emerald-500 bg-emerald-50/70 dark:border-emerald-900/70 dark:border-l-emerald-500 dark:bg-emerald-950/25",
  fuchsia:
    "border-l-[3px] border-fuchsia-300 border-l-fuchsia-500 bg-fuchsia-50/70 dark:border-fuchsia-900/70 dark:border-l-fuchsia-500 dark:bg-fuchsia-950/25",
  amber:
    "border-l-[3px] border-amber-300 border-l-amber-500 bg-amber-50/70 dark:border-amber-900/70 dark:border-l-amber-500 dark:bg-amber-950/25",
  blue: "border-l-[3px] border-blue-300 border-l-blue-500 bg-blue-50/70 dark:border-blue-900/70 dark:border-l-blue-500 dark:bg-blue-950/25",
  indigo:
    "border-l-[3px] border-indigo-300 border-l-indigo-500 bg-indigo-50/70 dark:border-indigo-900/70 dark:border-l-indigo-500 dark:bg-indigo-950/25",
  rose: "border-l-[3px] border-rose-300 border-l-rose-500 bg-rose-50/70 dark:border-rose-900/70 dark:border-l-rose-500 dark:bg-rose-950/25",
};

export function nodeTypeTone(
  nodeType: string,
  connectorType: string | null,
): string {
  return NODE_TONES[nodeToneColor(nodeType, connectorType)] ?? "";
}

/** Hue for a workflow node type. Exported so the canvas rail can colour by
 * what the step *is* while its border carries how the run is going. */
export function nodeTypeHue(
  nodeType: string,
  connectorType: string | null,
): string {
  return nodeToneColor(nodeType, connectorType);
}

function nodeToneColor(nodeType: string, connectorType: string | null): string {
  switch (nodeType) {
    case "connector_sync":
      if (connectorType === "firecrawl") return "orange";
      if (connectorType === "icloud_contacts") return "sky";
      return "cyan";
    case "transform_run":
      return "fuchsia";
    case "agent_run":
      return "amber";
    case "function_run":
      return "fuchsia";
    case "ontology_query":
    case "property_writeback":
    case "model_train":
    case "model_predict":
      return "violet";
    case "geocode":
    case "video_annotations":
      return "rose";
    case "web_enrich":
      return "orange";
    case "stream_analytics":
      return "rose";
    case "notification":
      return "blue";
    case "external_webhook":
      return "indigo";
    case "datatable_materialization":
      return "emerald";
    default:
      return "sky";
  }
}

function edgeColor(sourceNodeType: string, required: boolean): string {
  if (!required) return "var(--muted-foreground, #6b7280)";
  switch (sourceNodeType) {
    case "connector_sync":
      return "#0284c7";
    case "transform_run":
      return "#a21caf";
    case "stream_analytics":
      return "#e11d48";
    default:
      return "var(--primary, #2563eb)";
  }
}

export function nodeTypeDisplayLabel(
  node: ManagedPipelineNodeRead,
  connectorType: string | null,
  operationKind: string | null,
  nodeTypeDefinition: ManagedPipelineNodeTypeDefinition | null = null,
): string {
  if (node.node_type === "connector_sync" && connectorType) {
    return humanize(connectorType);
  }
  if (node.node_type === "transform_run" && operationKind) {
    return humanize(operationKind);
  }
  // The backend's label for this definition, as a catalog message so it localizes.
  if (nodeTypeDefinition?.key === APPLY_MAPPING_NODE_KEY) {
    return defineSourceText("Map into ontology");
  }
  return nodeTypeLabel(node.node_type);
}

function connectorTypeForNode(
  node: ManagedPipelineNodeRead,
  connectorsById: Map<string, AdminConnector>,
): string | null {
  if (node.node_type !== "connector_sync") return null;
  const configuredType = stringConfig(node.config, "connector_type");
  if (configuredType) return configuredType;
  const connectorId = stringConfig(node.config, "connector_id");
  return connectorId
    ? (connectorsById.get(connectorId)?.connector_type ?? null)
    : null;
}

export function designNodeStatus(node: ManagedPipelineNodeRead): string {
  if (!node.enabled) return "unconfigured";
  if (
    node.node_type === "connector_sync" &&
    !stringConfig(node.config, "connector_id")
  ) {
    return "unconfigured";
  }
  if (
    node.node_type === "transform_run" &&
    !stringConfig(node.config, "transform_id")
  ) {
    return "unconfigured";
  }
  return "configured";
}

function operationKindForNode(node: ManagedPipelineNodeRead): string | null {
  if (node.node_type !== "transform_run") return null;
  return stringConfig(node.config, "operation_kind");
}

function stringConfig(
  config: Record<string, unknown> | undefined,
  key: string,
) {
  const value = config?.[key];
  return typeof value === "string" && value.trim() ? value : null;
}

function humanize(value: string): string {
  return value
    .replace(/[_-]+/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}
