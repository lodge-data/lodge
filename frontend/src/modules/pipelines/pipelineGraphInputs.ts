import type {
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
} from "./api";
import { upstreamKeysFromPipelineNode } from "./pipelineDefinitionMutations";

export interface ResolvedPipelineInput {
  upstreamNodeKey: string;
  upstreamLabel: string;
  outputLabel: string;
  outputLabels: string[];
  assetKind: string | null;
  tableIds: string[];
}

export function resolvedPipelineInputs({
  definition,
  node,
  graphNode,
  graphNodesByKey,
}: {
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  graphNode?: ManagedPipelineGraphNode | null;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
}): ResolvedPipelineInput[] {
  const nodesByKey = new Map(definition.nodes.map((item) => [item.node_key, item]));
  return upstreamKeysForNode(node, graphNode).map((upstreamNodeKey) => {
    const upstreamGraphNode = graphNodesByKey.get(upstreamNodeKey);
    const upstreamNode = nodesByKey.get(upstreamNodeKey) ?? null;
    return {
      upstreamNodeKey,
      upstreamLabel:
        upstreamNode?.display_name ||
        upstreamGraphNode?.display_name ||
        upstreamNodeKey,
      outputLabel: graphNodeOutputLabel(upstreamGraphNode, upstreamNode),
      outputLabels: graphNodeOutputLabels(upstreamGraphNode, upstreamNode),
      assetKind: graphNodeOutputKind(upstreamGraphNode),
      tableIds: dataTableIdsFromGraphNode(upstreamGraphNode),
    };
  });
}

export function resolvedInputLabels({
  definition,
  node,
  graphNode,
  graphNodesByKey,
}: {
  definition: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  graphNode?: ManagedPipelineGraphNode | null;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
}): string[] {
  return resolvedPipelineInputs({
    definition,
    node,
    graphNode,
    graphNodesByKey,
  }).map((input) => input.outputLabel);
}

export function dataTableIdsFromGraphNode(
  graphNode: ManagedPipelineGraphNode | undefined | null,
): string[] {
  if (!graphNode) return [];
  const ids: string[] = [];
  const declared = graphNode.declared_output;
  if (declared?.asset_kind === "datatable" && declared.asset_id) {
    ids.push(declared.asset_id);
  }
  for (const asset of graphOutputAssets(graphNode)) {
    const tableId = dataTableIdFromAssetRecord(asset);
    if (tableId && !ids.includes(tableId)) ids.push(tableId);
  }
  for (const asset of graphNode.asset_refs) {
    const tableId = dataTableIdFromAssetRecord(asset);
    if (tableId && !ids.includes(tableId)) ids.push(tableId);
  }
  return ids;
}

export function graphNodeOutputLabel(
  graphNode: ManagedPipelineGraphNode | undefined | null,
  definitionNode?: ManagedPipelineNodeRead | null,
): string {
  return formatOutputLabels(graphNodeOutputLabels(graphNode, definitionNode));
}

export function graphNodeOutputLabels(
  graphNode: ManagedPipelineGraphNode | undefined | null,
  definitionNode?: ManagedPipelineNodeRead | null,
): string[] {
  if (!graphNode) return [definitionNode?.display_name || "Upstream output"];

  const datatableNames = uniqueStrings(
    graphOutputAssets(graphNode)
      .filter((asset) => asset.asset_kind === "datatable")
      .map(assetDisplayName),
  );
  if (datatableNames.length > 0) return datatableNames;

  const declared = graphNode.declared_output;
  if (declared?.asset_kind === "datatable" && declared.display_name) {
    return [declared.display_name];
  }
  if (declared?.asset_kind === "primitive_asset_bundle") {
    return [definitionNode?.display_name || graphNode.display_name || graphNode.node_key];
  }
  return [
    declared?.display_name ||
      definitionNode?.display_name ||
      graphNode.display_name ||
      graphNode.node_key,
  ];
}

export function graphNodeOutputKind(
  graphNode: ManagedPipelineGraphNode | undefined | null,
): string | null {
  if (!graphNode) return null;
  if (dataTableIdsFromGraphNode(graphNode).length > 0) return "datatable";
  return graphNode.declared_output?.asset_kind ?? null;
}

function upstreamKeysForNode(
  node: ManagedPipelineNodeRead,
  graphNode?: ManagedPipelineGraphNode | null,
): string[] {
  const keys = upstreamKeysFromPipelineNode(node);
  if (graphNode?.upstream_node_key) keys.push(graphNode.upstream_node_key);
  for (const upstream of graphNode?.upstream_node_keys ?? []) {
    if (upstream) keys.push(upstream);
  }
  return [...new Set(keys)];
}

function graphOutputAssets(
  graphNode: ManagedPipelineGraphNode,
): Array<Record<string, unknown>> {
  const outputAssets = graphNode.last_run?.output_assets;
  return Array.isArray(outputAssets)
    ? outputAssets.filter(
        (item): item is Record<string, unknown> => recordValue(item) !== null,
      )
    : [];
}

function dataTableIdFromAssetRecord(asset: Record<string, unknown>): string | null {
  return asset.asset_kind === "datatable" && typeof asset.asset_id === "string"
    ? asset.asset_id
    : null;
}

function assetDisplayName(asset: Record<string, unknown> | undefined): string | null {
  if (!asset) return null;
  const metadata = recordValue(asset.metadata);
  return firstString(
    asset.display_name,
    asset.name,
    asset.table_name,
    metadata?.display_name,
    metadata?.name,
    metadata?.table_name,
    metadata?.pg_table_name,
    asset.pg_table_name,
  );
}

function firstString(...values: unknown[]): string | null {
  for (const value of values) {
    if (typeof value === "string" && value.trim()) return value.trim();
  }
  return null;
}

function uniqueStrings(values: Array<string | null>): string[] {
  const out: string[] = [];
  for (const value of values) {
    if (!value || out.includes(value)) continue;
    out.push(value);
  }
  return out;
}

function formatOutputLabels(labels: string[]): string {
  if (labels.length <= 2) return labels.join(", ");
  return `${labels.slice(0, 2).join(", ")} +${labels.length - 2} more`;
}

function recordValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}
