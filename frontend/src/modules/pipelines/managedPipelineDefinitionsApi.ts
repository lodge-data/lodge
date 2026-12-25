import { apiFetch } from "@/api/client";
import type { TransformSummary } from "@/modules/transforms/api";

import type {
  DownstreamTransformAttachment,
  EntityResolutionContractPayload,
  EntityResolutionContractRead,
  ManagedPipelineDefinition,
  ManagedPipelineDefinitionCreatePayload,
  ManagedPipelineDefinitionUpdatePayload,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeSpec,
  ManagedPipelineNodeTypeDefinition,
  OntologyProjectionPolicyList,
  OntologyProjectionPolicyPayload,
  OntologyProjectionPolicyRead,
  PipelineNodeConnectorBindPayload,
  PipelineNodeConnectorCreatePayload,
  PipelineNodeConnectorResponse,
  PipelineNodeTransformBindPayload,
  PipelineNodeTransformCreatePayload,
  PipelineNodeTransformResponse,
  WorkflowAgentTaskRead,
  WorkflowAgentTaskUpdatePayload,
  ExternalTriggerDelivery,
  ExternalTriggerProvision,
  ExternalTriggerStatus,
  ExternalTriggerTestResult,
} from "./managedPipelineTypes";
import { defineSourceText } from "@/lib/i18n";


export function listManagedPipelineDefinitions(
  projectId: string,
  options: { signal?: AbortSignal } = {},
) {
  const query = new URLSearchParams({ project_id: projectId });
  return apiFetch<ManagedPipelineDefinition[]>(
    `/admin/pipelines/definitions?${query.toString()}`,
    { signal: options.signal },
  );
}

export function listManagedPipelineNodeTypes() {
  return apiFetch<ManagedPipelineNodeTypeDefinition[]>(
    "/admin/pipelines/node-types",
  );
}

export function createManagedPipelineDefinition(
  payload: ManagedPipelineDefinitionCreatePayload,
) {
  return apiFetch<ManagedPipelineDefinition>("/admin/pipelines/definitions", {
    method: "POST",
    body: JSON.stringify(payload),
  });
}

export function updateManagedPipelineDefinition(
  definitionId: string,
  payload: ManagedPipelineDefinitionUpdatePayload,
) {
  return apiFetch<ManagedPipelineDefinition>(
    `/admin/pipelines/definitions/${definitionId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}

export function getWorkflowAgentTask(agentTaskId: string) {
  return apiFetch<WorkflowAgentTaskRead>(
    `/admin/pipelines/agent-tasks/${agentTaskId}`,
  );
}

export function updateWorkflowAgentTask(
  agentTaskId: string,
  payload: WorkflowAgentTaskUpdatePayload,
) {
  return apiFetch<WorkflowAgentTaskRead>(
    `/admin/pipelines/agent-tasks/${agentTaskId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}

export function setManagedPipelineTriggersEnabled(
  definitionId: string,
  enabled: boolean,
) {
  return apiFetch<ManagedPipelineDefinition>(
    `/admin/pipelines/definitions/${definitionId}/${enabled ? "resume" : "pause"}`,
    {
      method: "POST",
    },
  );
}

export function getExternalTriggerStatus(triggerId: string) {
  return apiFetch<ExternalTriggerStatus>(
    `/admin/pipelines/triggers/${triggerId}/external-status`,
  );
}

export function rotateExternalTriggerSecret(triggerId: string) {
  return apiFetch<ExternalTriggerProvision>(
    `/admin/pipelines/triggers/${triggerId}/external-secret`,
    { method: "POST" },
  );
}

export function testExternalTrigger(triggerId: string) {
  return apiFetch<ExternalTriggerTestResult>(
    `/admin/pipelines/triggers/${triggerId}/external-test`,
    { method: "POST" },
  );
}

export function listExternalTriggerDeliveries(triggerId: string) {
  return apiFetch<ExternalTriggerDelivery[]>(
    `/admin/pipelines/triggers/${triggerId}/external-deliveries`,
  );
}

export interface PurgeNodeOutputsResult {
  documents_deleted: number;
  files_deleted: number;
  datatables_deleted: number;
  chunks_deleted: number;
  vectors_deleted: number;
}

export function purgeManagedPipelineNodeOutputs(
  definitionId: string,
  nodeKey: string,
) {
  return apiFetch<PurgeNodeOutputsResult>(
    `/admin/pipelines/definitions/${definitionId}/nodes/${encodeURIComponent(nodeKey)}/purge-outputs`,
    {
      method: "POST",
    },
  );
}

export function reviewFunctionPackageRequest(
  requestId: string,
  status: "approved" | "denied",
) {
  return apiFetch(`/ontology/function-package-requests/${requestId}`, {
    method: "PATCH",
    body: JSON.stringify({ status }),
  });
}

export function listOntologyProjectionPolicies(
  params: {
    projectId?: string;
    sourceAssetKind?: string;
    sourceAssetId?: string;
    sourceAssetIdIsNull?: boolean;
    targetAssetKey?: string;
    limit?: number;
  } = {},
) {
  const query = new URLSearchParams();
  if (params.projectId) query.set("project_id", params.projectId);
  if (params.sourceAssetKind)
    query.set("source_asset_kind", params.sourceAssetKind);
  if (params.sourceAssetId) query.set("source_asset_id", params.sourceAssetId);
  if (params.sourceAssetIdIsNull !== undefined) {
    query.set(
      "source_asset_id_is_null",
      params.sourceAssetIdIsNull ? "true" : "false",
    );
  }
  if (params.targetAssetKey)
    query.set("target_asset_key", params.targetAssetKey);
  if (params.limit) query.set("limit", String(params.limit));
  const suffix = query.toString() ? `?${query.toString()}` : "";
  return apiFetch<OntologyProjectionPolicyList>(
    `/admin/ontology/projection-policies${suffix}`,
  );
}

export function createOntologyProjectionPolicy(
  payload: OntologyProjectionPolicyPayload,
) {
  return apiFetch<OntologyProjectionPolicyRead>(
    "/admin/ontology/projection-policies",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function updateOntologyProjectionPolicy(
  policyId: string,
  payload: OntologyProjectionPolicyPayload,
) {
  return apiFetch<OntologyProjectionPolicyRead>(
    `/admin/ontology/projection-policies/${policyId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}

export function listEntityResolutionContracts(params: {
  projectId: string;
  entityType?: string;
  includeDisabled?: boolean;
}) {
  const query = new URLSearchParams();
  query.set("project_id", params.projectId);
  if (params.entityType) query.set("entity_type_name", params.entityType);
  if (params.includeDisabled !== undefined) {
    query.set("include_disabled", params.includeDisabled ? "true" : "false");
  }
  return apiFetch<EntityResolutionContractRead[]>(
    `/admin/entity-resolution-contracts?${query.toString()}`,
  );
}

export function createEntityResolutionContract(
  payload: EntityResolutionContractPayload,
) {
  return apiFetch<EntityResolutionContractRead>(
    "/admin/entity-resolution-contracts",
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function updateEntityResolutionContract(
  contractId: string,
  payload: EntityResolutionContractPayload,
) {
  return apiFetch<EntityResolutionContractRead>(
    `/admin/entity-resolution-contracts/${contractId}`,
    {
      method: "PATCH",
      body: JSON.stringify(payload),
    },
  );
}

export function createPipelineNodeConnector(
  definitionId: string,
  nodeKey: string,
  payload: PipelineNodeConnectorCreatePayload,
) {
  return apiFetch<PipelineNodeConnectorResponse>(
    `/admin/pipelines/definitions/${definitionId}/nodes/${encodeURIComponent(nodeKey)}/connector`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function bindPipelineNodeConnector(
  definitionId: string,
  nodeKey: string,
  payload: PipelineNodeConnectorBindPayload,
) {
  return apiFetch<PipelineNodeConnectorResponse>(
    `/admin/pipelines/definitions/${definitionId}/nodes/${encodeURIComponent(nodeKey)}/connector-binding`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function createPipelineNodeTransform(
  definitionId: string,
  nodeKey: string,
  payload: PipelineNodeTransformCreatePayload,
) {
  return apiFetch<PipelineNodeTransformResponse>(
    `/admin/pipelines/definitions/${definitionId}/nodes/${encodeURIComponent(nodeKey)}/transform`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function bindPipelineNodeTransform(
  definitionId: string,
  nodeKey: string,
  payload: PipelineNodeTransformBindPayload,
) {
  return apiFetch<PipelineNodeTransformResponse>(
    `/admin/pipelines/definitions/${definitionId}/nodes/${encodeURIComponent(nodeKey)}/transform-binding`,
    {
      method: "POST",
      body: JSON.stringify(payload),
    },
  );
}

export function archiveManagedPipelineDefinition(definitionId: string) {
  return apiFetch<void>(`/admin/pipelines/definitions/${definitionId}`, {
    method: "DELETE",
  });
}

export function pipelineNodeToSpec(
  node: ManagedPipelineNodeRead,
): ManagedPipelineNodeSpec {
  return {
    node_key: node.node_key,
    node_type: node.node_type,
    display_name: node.display_name,
    config: { ...(node.config ?? {}) },
    dependencies: (node.dependencies ?? []).map((dependency) => ({
      node_key: dependency.node_key,
      required: dependency.required ?? true,
      on_failure: dependency.on_failure ?? "stop_downstream",
      include_upstream: dependency.include_upstream ?? false,
    })),
    position: { ...(node.position ?? {}) },
    enabled: node.enabled,
  };
}

export function dependentNodeKeys(
  definition: ManagedPipelineDefinition,
  nodeKey: string,
): string[] {
  return definition.nodes
    .filter((node) => dependsOn(node, nodeKey))
    .map((node) => node.node_key)
    .sort((a, b) => a.localeCompare(b));
}

export function pipelineNodeRemovalSpecs(
  definition: ManagedPipelineDefinition,
  nodeKey: string,
): ManagedPipelineNodeSpec[] {
  const dependents = dependentNodeKeys(definition, nodeKey);
  if (dependents.length > 0) {
    throw new Error(
      defineSourceText("Cannot remove {value0}; downstream nodes still depend on it: {value1}", { value0: nodeKey, value1: dependents.join(", ") }),
    );
  }
  return definition.nodes
    .filter((node) => node.node_key !== nodeKey)
    .map(pipelineNodeToSpec);
}

function configString(
  config: Record<string, unknown> | undefined,
  key: string,
): string | null {
  const value = config?.[key];
  return typeof value === "string" && value.trim() ? value : null;
}

function dependsOn(node: ManagedPipelineNodeRead, nodeKey: string): boolean {
  return (node.dependencies ?? []).some(
    (dependency) => dependency.node_key === nodeKey,
  );
}

function connectorNodeForDefinition(
  definition: ManagedPipelineDefinition,
  connectorId: string,
): ManagedPipelineNodeRead | null {
  return (
    definition.nodes.find(
      (node) =>
        node.node_type === "connector_sync" &&
        configString(node.config, "connector_id") === connectorId,
    ) ?? null
  );
}

export function downstreamTransformAttachmentsForConnector(
  definitions: ManagedPipelineDefinition[],
  connectorId: string,
  transforms: TransformSummary[],
): DownstreamTransformAttachment[] {
  const transformNameById = new Map(
    transforms.map((transform) => [transform.id, transform.display_name]),
  );
  const attachments: DownstreamTransformAttachment[] = [];

  for (const definition of definitions) {
    if (definition.archived_at !== null) continue;
    const connectorNode = connectorNodeForDefinition(definition, connectorId);
    if (connectorNode === null) continue;

    for (const node of definition.nodes) {
      if (
        node.node_type !== "transform_run" ||
        !dependsOn(node, connectorNode.node_key)
      ) {
        continue;
      }
      const transformId = configString(node.config, "transform_id");
      if (transformId === null) continue;
      const dependentNodeKeys = definition.nodes
        .filter((candidate) => dependsOn(candidate, node.node_key))
        .map((candidate) => candidate.node_key);
      attachments.push({
        id: `${definition.id}:${node.node_key}`,
        definition,
        definitionId: definition.id,
        definitionName: definition.name,
        definitionVersion: definition.active_version,
        connectorNodeKey: connectorNode.node_key,
        nodeKey: node.node_key,
        transformId,
        transformName:
          transformNameById.get(transformId) ??
          node.display_name ??
          transformId,
        enabled: node.enabled,
        publishedOnly: node.config?.published_only === true,
        dependentNodeKeys,
        canRemove: dependentNodeKeys.length === 0,
      });
    }
  }

  return attachments.sort((a, b) =>
    a.transformName.localeCompare(b.transformName),
  );
}
