import type { SchemaFormDataTableOption } from "@/modules/admin/connectors/SchemaForm";
import type { SchemaFormValue } from "@/api/types";
import type {
  ConnectorTypeSpec,
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
} from "../api";
import type { ConnectorDatatableBindingField } from "../connectorBindingFields";
import {
  dataTableIdsFromGraphNode,
  graphNodeOutputLabel,
} from "../pipelineGraphInputs";

export interface ConnectorRuntimeInputDetail {
  upstreamNodeKey: string;
  upstreamLabel: string;
  configField: string;
  fieldLabel: string;
  outputLabel: string;
  datatableOption: SchemaFormDataTableOption | null;
}

export function connectorRuntimeInputDetails({
  bindings,
  bindingFields,
  datatableOptions,
  definition,
  graphNodesByKey,
}: {
  bindings: Record<string, string>;
  bindingFields: ConnectorDatatableBindingField[];
  datatableOptions: SchemaFormDataTableOption[];
  definition: ManagedPipelineDefinition;
  graphNodesByKey: Map<string, ManagedPipelineGraphNode>;
}): ConnectorRuntimeInputDetail[] {
  const fieldsByKey = new Map(bindingFields.map((field) => [field.key, field]));
  const tablesById = new Map(
    datatableOptions.map((table) => [table.id, table]),
  );
  return Object.entries(bindings).map(([upstreamNodeKey, configField]) => {
    const upstreamNode =
      definition.nodes.find((item) => item.node_key === upstreamNodeKey) ??
      null;
    const upstreamGraphNode = graphNodesByKey.get(upstreamNodeKey) ?? null;
    const tableId = dataTableIdsFromGraphNode(upstreamGraphNode)[0] ?? null;
    const datatableOption = tableId ? (tablesById.get(tableId) ?? null) : null;
    const field = fieldsByKey.get(configField);
    return {
      upstreamNodeKey,
      upstreamLabel:
        upstreamNode?.display_name ||
        upstreamGraphNode?.display_name ||
        upstreamNodeKey,
      configField,
      fieldLabel: field?.label ?? humanConnectorType(configField),
      outputLabel:
        datatableOption?.displayName ??
        graphNodeOutputLabel(upstreamGraphNode, upstreamNode),
      datatableOption,
    };
  });
}

export function mergeDatatableOptions(
  datatableOptions: SchemaFormDataTableOption[],
  details: ConnectorRuntimeInputDetail[],
): SchemaFormDataTableOption[] {
  const byId = new Map(datatableOptions.map((option) => [option.id, option]));
  for (const detail of details) {
    if (detail.datatableOption && !byId.has(detail.datatableOption.id)) {
      byId.set(detail.datatableOption.id, detail.datatableOption);
    }
  }
  return [...byId.values()];
}

export function omitSchemaFields(
  schema: NonNullable<ConnectorTypeSpec["config_schema"]>,
  hiddenFields: ReadonlySet<string>,
): NonNullable<ConnectorTypeSpec["config_schema"]> {
  if (hiddenFields.size === 0) return schema;
  const properties = Object.fromEntries(
    Object.entries(schema.properties ?? {}).filter(
      ([key]) => !hiddenFields.has(key),
    ),
  );
  const required = (schema.required ?? []).filter(
    (key) => !hiddenFields.has(key),
  );
  return { ...schema, properties, required };
}

export function stripRuntimeFields(
  value: SchemaFormValue,
  runtimeFields: ReadonlySet<string>,
): SchemaFormValue {
  if (runtimeFields.size === 0) return value;
  const next = { ...value };
  for (const field of runtimeFields) delete next[field];
  return next;
}

export function cleanConnectorProviderConfig(
  value: SchemaFormValue,
): SchemaFormValue {
  if (
    value.operation === "search" &&
    typeof value.query_template === "string" &&
    value.query_template.trim().length > 0
  ) {
    const next = { ...value };
    delete next.seed_column;
    return next;
  }
  return value;
}

export function humanConnectorType(
  connectorType: string | null | undefined,
): string {
  if (!connectorType) return "Connector";
  return connectorType
    .split("_")
    .map((segment) => segment.charAt(0).toUpperCase() + segment.slice(1))
    .join(" ");
}

export function upstreamKeysFromNode(node: ManagedPipelineNodeRead): string[] {
  const keys: string[] = [];
  const rawMany = node.config?.upstream_node_keys;
  if (Array.isArray(rawMany)) {
    for (const value of rawMany) {
      if (typeof value === "string" && value.trim()) keys.push(value.trim());
    }
  }
  for (const dependency of node.dependencies ?? []) {
    if (typeof dependency.node_key === "string" && dependency.node_key.trim()) {
      keys.push(dependency.node_key.trim());
    }
  }
  return [...new Set(keys)];
}

export function bindingSelectionsFromNode(
  node: ManagedPipelineNodeRead,
): Record<string, string> {
  const selections: Record<string, string> = {};
  const raw = node.config?.input_bindings;
  if (!Array.isArray(raw)) return selections;
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const binding = item as Record<string, unknown>;
    const upstream = binding.upstream_node_key;
    const field = binding.config_field;
    if (typeof upstream === "string" && typeof field === "string") {
      selections[upstream] = field;
    }
  }
  return selections;
}

export function normalizedBindingDraft(
  draft: Record<string, string>,
  upstreamNodeKeys: string[],
): Record<string, string> {
  const upstreams = new Set(upstreamNodeKeys);
  return Object.fromEntries(
    Object.entries(draft)
      .map(([nodeKey, field]) => [nodeKey.trim(), field.trim()])
      .filter(([nodeKey, field]) => upstreams.has(nodeKey) && field),
  );
}

export function sameStringSet(left: string[], right: string[]): boolean {
  if (left.length !== right.length) return false;
  const rightSet = new Set(right);
  return left.every((value) => rightSet.has(value));
}

export function shallowRecordEqual(
  left: Record<string, string>,
  right: Record<string, string>,
): boolean {
  const leftKeys = Object.keys(left);
  const rightKeys = Object.keys(right);
  if (leftKeys.length !== rightKeys.length) return false;
  return leftKeys.every((key) => left[key] === right[key]);
}

export function recordValue(value: unknown): Record<string, unknown> | null {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}

/**
 * Like recordValue, but treats an EMPTY object as absent. Used for the
 * node-level connector_config override: nodes are commonly written with
 * ``connector_config: {}``, and letting that empty object win over the
 * connector's own config_json makes a fully configured connector render
 * as unconfigured in the inspector.
 */
export function nonEmptyRecordValue(
  value: unknown,
): Record<string, unknown> | null {
  const record = recordValue(value);
  return record && Object.keys(record).length > 0 ? record : null;
}
