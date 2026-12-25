import type {
  ManagedPipelineDefinition,
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  FunctionRead,
} from "@/modules/pipelines/api";
import {
  settingsFields,
  settingsFromNode,
  validateRequiredSettings,
} from "./WorkflowAutomationSettingsModel";

export interface AutomationReadiness {
  ready: boolean;
  blockingReasons: string[];
}

export function workflowAutomationReadiness(
  functions: FunctionRead[],
  definition?: Pick<ManagedPipelineDefinition, "archived_at"> & {
    nodes?: ManagedPipelineNodeRead[];
  } | null,
  graphWarnings: Array<Record<string, unknown>> = [],
  nodeTypes: ManagedPipelineNodeTypeDefinition[] = [],
): AutomationReadiness {
  // Only things that genuinely stop a run belong here. Source review and
  // activation used to: they no longer exist, because an automation runs on
  // its project branch and merging that branch is the review.
  const blockingReasons: string[] = [];
  if (definition?.archived_at) {
    blockingReasons.push("Pipeline is archived");
  }
  const deniedPackageCount = functions.reduce((count, functionAsset) => {
    return (
      count +
      (functionAsset.package_requests ?? []).filter(
        (request) => request.status === "denied",
      ).length
    );
  }, 0);
  if (deniedPackageCount > 0) {
    blockingReasons.push(
      `${deniedPackageCount} package request${
        deniedPackageCount === 1 ? "" : "s"
      } denied and must be replaced`,
    );
  }
  const pendingPackageCount = functions.reduce((count, functionAsset) => {
    return (
      count +
      (functionAsset.package_requests ?? []).filter(
        (request) => request.status === "requested",
      ).length
    );
  }, 0);
  if (pendingPackageCount > 0) {
    blockingReasons.push(
      `${pendingPackageCount} package request${
        pendingPackageCount === 1 ? "" : "s"
      } waiting for review`,
    );
  }
  const configurationIssues = functionAssetConfigurationIssues(functions, definition?.nodes ?? []);
  const nodeConfigIssues = requiredNodeConfigurationIssues(
    definition?.nodes ?? [],
    nodeTypes,
  );
  const totalConfigurationIssues = configurationIssues + nodeConfigIssues;
  if (totalConfigurationIssues > 0) {
    blockingReasons.push(
      `${totalConfigurationIssues} node configuration issue${
        totalConfigurationIssues === 1 ? "" : "s"
      } must be resolved`,
    );
  }
  const graphErrors = graphWarnings.filter(isGraphError);
  if (graphErrors.length > 0) {
    blockingReasons.push(
      `${graphErrors.length} graph issue${
        graphErrors.length === 1 ? "" : "s"
      } must be resolved`,
    );
  }
  return {
    ready: blockingReasons.length === 0,
    blockingReasons,
  };
}

function requiredNodeConfigurationIssues(
  nodes: ManagedPipelineNodeRead[],
  nodeTypes: ManagedPipelineNodeTypeDefinition[],
): number {
  const definitionsByType = uniqueDefinitionsByNodeType(nodeTypes);
  let issues = 0;
  for (const node of nodes) {
    if (!node.enabled) continue;
    const definition = definitionsByType.get(node.node_type);
    if (!definition) continue;
    for (const key of definition.executable_required_config ?? []) {
      if (isUnset(node.config[key])) {
        issues += 1;
        break;
      }
    }
  }
  return issues;
}

function uniqueDefinitionsByNodeType(
  nodeTypes: ManagedPipelineNodeTypeDefinition[],
): Map<string, ManagedPipelineNodeTypeDefinition> {
  const byType = new Map<string, ManagedPipelineNodeTypeDefinition>();
  const duplicated = new Set<string>();
  for (const definition of nodeTypes) {
    if (byType.has(definition.node_type)) {
      duplicated.add(definition.node_type);
      continue;
    }
    byType.set(definition.node_type, definition);
  }
  for (const nodeType of duplicated) {
    byType.delete(nodeType);
  }
  return byType;
}

function functionAssetConfigurationIssues(
  functions: FunctionRead[],
  nodes: ManagedPipelineNodeRead[],
): number {
  const functionAssetById = new Map(functions.map((functionAsset) => [functionAsset.id, functionAsset]));
  let issues = 0;
  for (const node of nodes) {
    if (!node.enabled) continue;
    if (node.node_type !== "function_run") continue;
    const functionId = node.config.function_id;
    if (typeof functionId !== "string") continue;
    const functionAsset = functionAssetById.get(functionId);
    if (!functionAsset) continue;
    const fields = settingsFields(functionAsset.settings_schema);
    const requiredError = validateRequiredSettings(fields, settingsFromNode(node));
    if (requiredError) issues += 1;
    const rowLimit = node.config.input_row_limit;
    if (
      rowLimit != null &&
      (typeof rowLimit !== "number" ||
        !Number.isInteger(rowLimit) ||
        rowLimit < 1 ||
        rowLimit > 5000)
    ) {
      issues += 1;
    }
  }
  return issues;
}

function isGraphError(warning: Record<string, unknown>): boolean {
  const severity = warning.severity;
  if (typeof severity === "string") {
    return severity.toLowerCase() === "error";
  }
  const level = warning.level;
  if (typeof level === "string") {
    return level.toLowerCase() === "error";
  }
  return false;
}

function isUnset(value: unknown): boolean {
  return value === undefined || value === null || value === "";
}
