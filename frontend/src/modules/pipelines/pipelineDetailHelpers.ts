import type { SchemaFormValue } from "@/api/types";

import type {
  AdminConnector,
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  PipelineNodeConnectorRead,
} from "./api";
import { dataTableIdsFromGraphNode } from "./pipelineGraphInputs";
import { upstreamKeysFromPipelineNode } from "./pipelineDefinitionMutations";
import { defineSourceText } from "@/lib/i18n";

export const RENDERABLE_NODE_TYPES = new Set([
  "connector_sync",
  "external_webhook",
  "connector_write",
  "transform_run",
  "stream_analytics",
  "notification",
  "quality_check",
  "datatable_materialization",
]);

export function configString(
  config: Record<string, unknown> | undefined,
  key: string,
): string | null {
  const value = config?.[key];
  return typeof value === "string" && value.trim() ? value : null;
}

export function topoSortNodes(
  nodes: ManagedPipelineNodeRead[],
): ManagedPipelineNodeRead[] {
  const byKey = new Map(nodes.map((node) => [node.node_key, node]));
  const depth = new Map<string, number>();
  const visiting = new Set<string>();

  function computeDepth(key: string): number {
    if (depth.has(key)) return depth.get(key)!;
    if (visiting.has(key)) return 0;
    visiting.add(key);
    const node = byKey.get(key);
    const deps = node?.dependencies ?? [];
    const d =
      deps.length === 0
        ? 0
        : 1 + Math.max(...deps.map((dep) => computeDepth(dep.node_key)));
    visiting.delete(key);
    depth.set(key, d);
    return d;
  }

  for (const node of nodes) computeDepth(node.node_key);
  return [...nodes].sort((left, right) => {
    const leftDepth = depth.get(left.node_key) ?? 0;
    const rightDepth = depth.get(right.node_key) ?? 0;
    if (leftDepth !== rightDepth) return leftDepth - rightDepth;
    return left.node_key.localeCompare(right.node_key);
  });
}

/** The Map into ontology step: a datatable_materialization node in mode apply_mapping. */
export const APPLY_MAPPING_NODE_KEY = "ontology:apply_mapping";

export function nodeTypeDefinitionForNode({
  node,
  nodeTypes,
  connectors,
  transforms,
}: {
  node: ManagedPipelineNodeRead;
  nodeTypes: ManagedPipelineNodeTypeDefinition[];
  connectors: AdminConnector[];
  transforms: Array<{
    id: string;
    kind: string;
  }>;
}): ManagedPipelineNodeTypeDefinition | null {
  const config = node.config ?? {};
  if (node.node_type === "connector_sync") {
    const connectorType =
      stringConfig(config, "connector_type") ??
      connectors.find(
        (connector) => connector.id === stringConfig(config, "connector_id"),
      )?.connector_type ??
      null;
    return findNodeTypeDefinition(
      nodeTypes,
      connectorType ? `connector:${connectorType}` : null,
      node.node_type,
    );
  }

  if (node.node_type === "transform_run") {
    const boundTransform = transforms.find(
      (transform) => transform.id === stringConfig(config, "transform_id"),
    );
    const transformKind =
      stringConfig(config, "transform_kind") ?? boundTransform?.kind ?? null;
    const concreteKey = transformKind ? `transform:${transformKind}` : null;
    return findNodeTypeDefinition(nodeTypes, concreteKey, node.node_type);
  }

  if (
    node.node_type === "datatable_materialization" &&
    stringConfig(config, "mode") === "apply_mapping"
  ) {
    return findNodeTypeDefinition(
      nodeTypes,
      APPLY_MAPPING_NODE_KEY,
      node.node_type,
    );
  }

  const staticNodeKeys: Record<string, string> = {
    datatable_materialization: "datatable:materialize",
    external_webhook: "webhook:external",
    notification: "notification:channel",
    quality_check: "quality:check",
    stream_analytics: "analytics:stream-frontier",
  };
  return findNodeTypeDefinition(
    nodeTypes,
    staticNodeKeys[node.node_type] ?? null,
    node.node_type,
  );
}

export function formatNodeTypeLoadError(err: unknown): string {
  const message =
    err instanceof Error
      ? err.message
      : defineSourceText("Failed to load pipeline node types");
  if (/not found/i.test(message)) {
    return defineSourceText(
      "Pipeline node types are not available from the API yet. Restart the backend and reload this page.",
    );
  }
  return defineSourceText("Pipeline node types could not be loaded: {value0}", {
    value0: message,
  });
}

export function adminConnectorFromPipelineNode(
  connector: PipelineNodeConnectorRead,
  projectName: string,
): AdminConnector {
  return {
    id: connector.id,
    project_id: connector.project_id,
    project_name: projectName,
    connector_type: connector.connector_type,
    display_name: connector.display_name,
    status: connectorStatus(connector.status),
    last_sync_at: connector.last_sync_at,
    consecutive_failures: connector.consecutive_failures,
    last_error_at: connector.last_error_at,
    last_error_kind: connector.last_error_kind,
    last_error_message: null,
    last_error_code: null,
    config_json: connector.config_json,
    last_sync_summary: connector.last_sync_summary,
    created_at: connector.created_at,
    ingestion_status: undefined,
  };
}

export function preferredDataTableIdForNode(
  definition: ManagedPipelineDefinition,
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>,
  nodeKey: string,
): string | null {
  return (
    dataTableIdsForNodeInputs(definition, graphNodesByKey, nodeKey)[0] ?? null
  );
}

export function dataTableIdsForNodeInputs(
  definition: ManagedPipelineDefinition,
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>,
  nodeKey: string,
): string[] {
  const node = definition.nodes.find(
    (candidate) => candidate.node_key === nodeKey,
  );
  if (!node) return [];
  const ids: string[] = [];
  for (const upstreamKey of upstreamKeysFromPipelineNode(node)) {
    for (const tableId of dataTableIdsFromGraphNode(
      graphNodesByKey.get(upstreamKey),
    )) {
      if (!ids.includes(tableId)) ids.push(tableId);
    }
  }
  return ids;
}

export function buildConnectorCreateInitialConfig({
  connectorType,
  definition,
  graphNodesByKey,
  nodeKey,
  nodeTypes,
}: {
  connectorType: string | null;
  definition: ManagedPipelineDefinition;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
  nodeKey: string;
  nodeTypes: ManagedPipelineNodeTypeDefinition[];
}): SchemaFormValue {
  const upstreamTableId = preferredDataTableIdForNode(
    definition,
    graphNodesByKey,
    nodeKey,
  );
  if (!connectorType || !upstreamTableId) return {};
  const configProperties = connectorConfigProperties(connectorType, nodeTypes);
  const initial: SchemaFormValue = {};
  if (
    configProperties &&
    Object.prototype.hasOwnProperty.call(configProperties, "seed_datatable_id")
  ) {
    initial.seed_datatable_id = upstreamTableId;
  }
  if (enumContains(configProperties?.seed_mode, "datatable")) {
    initial.seed_mode = "datatable";
  }
  if (
    connectorType === "firecrawl" &&
    enumContains(configProperties?.operation, "search")
  ) {
    initial.operation = "search";
  }
  return initial;
}

function findNodeTypeDefinition(
  nodeTypes: ManagedPipelineNodeTypeDefinition[],
  preferredKey: string | null,
  fallbackNodeType: string,
): ManagedPipelineNodeTypeDefinition | null {
  if (preferredKey) {
    const exact = nodeTypes.find((nodeType) => nodeType.key === preferredKey);
    if (exact) return exact;
  }
  return (
    nodeTypes.find((nodeType) => nodeType.node_type === fallbackNodeType) ??
    null
  );
}

function stringConfig(
  config: Record<string, unknown>,
  key: string,
): string | null {
  const value = config[key];
  return typeof value === "string" && value.trim() ? value : null;
}

function connectorStatus(status: string): AdminConnector["status"] {
  return status === "error" || status === "disconnected" ? status : "active";
}

function connectorConfigProperties(
  connectorType: string,
  nodeTypes: ManagedPipelineNodeTypeDefinition[],
): Record<string, unknown> | null {
  const nodeType = nodeTypes.find(
    (candidate) => candidate.key === `connector:${connectorType}`,
  );
  const draftProperties = recordValue(
    nodeType?.draft_config_schema?.properties,
  );
  const configSchema = recordValue(draftProperties?.config);
  return recordValue(configSchema?.properties);
}

function enumContains(schema: unknown, expected: string): boolean {
  const schemaRecord = recordValue(schema);
  return (
    Array.isArray(schemaRecord?.enum) && schemaRecord.enum.includes(expected)
  );
}

function recordValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}
