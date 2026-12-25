import type {
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
  ManagedPipelineRunNodeRead,
} from "../api";
import { upstreamKeysFromPipelineNode } from "../pipelineDefinitionMutations";
import { graphNodeOutputLabels } from "../pipelineGraphInputs";
import {
  isLiveRunNode,
  markLive,
  previewablePipelineOutput,
} from "../pipelineOutputPreviews";
import { defineSourceText } from "@/lib/i18n";
import {
  isOperatorVisiblePipelineOutput,
  outputAssetLabel,
} from "../managedPipelineUi";

export function inputLabelsForNode(
  node: ManagedPipelineNodeRead,
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>,
  nodesByKey: Map<string, ManagedPipelineNodeRead>,
  runNodesByKey: Map<string, ManagedPipelineRunNodeRead>,
): string[] {
  const keys = upstreamKeysFromPipelineNode(node);
  return uniqueLabels(
    keys.flatMap((upstreamKey) =>
      visibleOutputLabelsForNode({
        graphNode: graphNodesByKey.get(upstreamKey) ?? null,
        runNode: runNodesByKey.get(upstreamKey) ?? null,
        definitionNode: nodesByKey.get(upstreamKey) ?? null,
      }),
    ),
  );
}

export function outputLabelsForNode(
  node: ManagedPipelineNodeRead,
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>,
  runNodesByKey: Map<string, ManagedPipelineRunNodeRead>,
): string[] {
  const graphNode = graphNodesByKey.get(node.node_key);
  if (!graphNode?.declared_output && !graphNode?.last_run) return [];
  return visibleOutputLabelsForNode({
    graphNode: graphNode ?? null,
    runNode: runNodesByKey.get(node.node_key) ?? null,
    definitionNode: node,
  });
}

function visibleOutputLabelsForNode({
  graphNode,
  runNode,
  definitionNode,
}: {
  graphNode: ManagedPipelineGraphNode | null;
  runNode: ManagedPipelineRunNodeRead | null;
  definitionNode: ManagedPipelineNodeRead | null;
}): string[] {
  const assets = concreteOutputAssets(runNode, graphNode);
  if (assets.length > 0) {
    return uniqueLabels(
      assets
        .map((asset) => outputAssetLabel(asset).replace(/^DataTable: /, ""))
        .filter((label) => label.trim().length > 0),
    );
  }
  return graphNodeOutputLabelsWithoutHiddenAssets(graphNode, definitionNode);
}

function graphNodeOutputLabelsWithoutHiddenAssets(
  graphNode: ManagedPipelineGraphNode | null,
  definitionNode: ManagedPipelineNodeRead | null,
): string[] {
  if (!graphNode) return graphNodeOutputLabels(graphNode, definitionNode);
  const outputAssets = graphNode.last_run?.output_assets;
  const hasNonVisibleConcreteOutputs =
    Array.isArray(outputAssets) &&
    outputAssets.some(
      (asset) =>
        asset !== null &&
        typeof asset === "object" &&
        !Array.isArray(asset) &&
        !isOperatorVisiblePipelineOutput(asset as Record<string, unknown>),
    );
  if (hasNonVisibleConcreteOutputs) {
    return [
      definitionNode?.display_name ||
        graphNode.display_name ||
        graphNode.declared_output?.display_name ||
        graphNode.node_key,
    ];
  }
  return graphNodeOutputLabels(graphNode, definitionNode);
}

function uniqueLabels(labels: string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const label of labels) {
    const trimmed = label.trim();
    if (!trimmed || seen.has(trimmed)) continue;
    seen.add(trimmed);
    out.push(trimmed);
  }
  return out;
}

export function concreteOutputAssets(
  runNode: ManagedPipelineRunNodeRead | null,
  graphNode: ManagedPipelineGraphNode | null,
): Array<Record<string, unknown>> {
  if (runNode?.output_assets?.length) {
    return displayableOutputAssets(runNode.output_assets);
  }
  const graphOutputAssets = graphNode?.last_run?.output_assets;
  const assets = Array.isArray(graphOutputAssets)
    ? graphOutputAssets.filter(
        (asset): asset is Record<string, unknown> =>
          asset !== null && typeof asset === "object" && !Array.isArray(asset),
      )
    : [];
  return displayableOutputAssets(assets);
}

function displayableOutputAssets(
  assets: Array<Record<string, unknown>>,
): Array<Record<string, unknown>> {
  const visibleAssets = assets.filter(isOperatorVisiblePipelineOutput);
  const materialized = visibleAssets.filter(
    (asset) =>
      asset.asset_kind !== "ingestion_job" &&
      asset.role !== "connector_sync_job",
  );
  return prioritizeUsefulOutputs(
    materialized.length > 0 ? materialized : visibleAssets,
  );
}

function prioritizeUsefulOutputs(
  assets: Array<Record<string, unknown>>,
): Array<Record<string, unknown>> {
  return [...assets].sort(
    (left, right) => outputPriority(left) - outputPriority(right),
  );
}

function outputPriority(asset: Record<string, unknown>): number {
  if (asset.asset_kind === "document_workspace") return 0;
  if (asset.asset_kind === "datatable") return 1;
  if (asset.asset_kind === "primitive_asset_bundle") return 2;
  if (asset.asset_kind === "conversation") return 8;
  if (asset.asset_kind === "workflow_agent_task_run") return 9;
  return 4;
}

export function outputPillLabel(
  assetKind: string,
  assetId: string | null,
): string {
  switch (assetKind) {
    case "datatable":
      return assetId ? defineSourceText("Table") : defineSourceText("Tables");
    case "primitive_asset_bundle":
      return defineSourceText("Assets");
    case "document":
      return defineSourceText("Document");
    case "documents":
      return defineSourceText("Documents");
    case "tabular_ontology_mapping":
      return defineSourceText("Entities");
    case "ontology_projection_run":
      return defineSourceText("Projection");
    case "entity_resolution":
      return defineSourceText("Resolution");
    case "transform":
      return defineSourceText("Transform");
    default:
      return assetKind.replace(/_/g, " ");
  }
}

/** Preserve the locator in the original run, before filtering and sorting outputs. */
export function concreteOutputPreview(
  asset: Record<string, unknown>,
  projectId: string,
  runNode: ManagedPipelineRunNodeRead | null,
  graphNode: ManagedPipelineGraphNode | null,
) {
  const runIndex = runNode?.output_assets.indexOf(asset) ?? -1;
  if (runNode && runIndex >= 0) {
    return markLive(
      previewablePipelineOutput(
        asset,
        runIndex,
        projectId,
        runNode.run_id,
        runNode.node_key,
      ),
      isLiveRunNode(runNode),
    );
  }
  const saved = graphNode?.last_run;
  const outputs = saved?.output_assets;
  const index = Array.isArray(outputs) ? outputs.indexOf(asset) : -1;
  return previewablePipelineOutput(
    asset,
    Math.max(0, index),
    projectId,
    index >= 0 && typeof saved?.run_id === "string" ? saved.run_id : undefined,
    graphNode?.node_key,
  );
}
