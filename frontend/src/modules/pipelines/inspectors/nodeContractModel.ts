// Plain data behind the step summary: what a step needs, reads, and makes.

import {
  defineText,
  getActiveLocale,
  type I18nContextValue,
  type LocalizedText,
} from "@/lib/i18n";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineDeclaredAsset,
  ManagedPipelineGraphNode,
  ManagedPipelineNodePort,
  ManagedPipelineNodeRead,
} from "../api";
import { runAfterKeysFromPipelineNode } from "../pipelineDefinitionMutations";
import { outputPillLabel } from "../pipelineCanvas/graphOutputs";
import { resolvedPipelineInputs } from "../pipelineGraphInputs";

export interface DisplayAsset {
  key: string;
  label: LocalizedText;
  assetKind: string;
  assetId?: string | null;
  detail?: string | null;
  required?: boolean;
}

export function contractStatus(
  enabled: boolean,
  missingRequired: string[],
): {
  kind: "draft" | "missing" | "ready";
  label: LocalizedText;
  detail: LocalizedText;
} {
  if (missingRequired.length > 0) {
    return {
      kind: "missing",
      label: defineText("Needs setup"),
      detail: missingRequiredDetail(missingRequired),
    };
  }
  if (!enabled) {
    return {
      kind: "draft",
      label: defineText("Paused"),
      detail: defineText(
        "Pipeline runs skip this step. Resume it from the ⋯ menu at the bottom.",
      ),
    };
  }
  return {
    kind: "ready",
    label: defineText("Ready to run"),
    detail: defineText("Everything this step needs is set up."),
  };
}

function missingRequiredDetail(missingRequired: string[]): string {
  if (missingRequired.includes("connector_id")) {
    return "Create a new connection or reuse existing credentials before this connector can run.";
  }
  if (missingRequired.includes("transform_id")) {
    return "Create a new transform or copy an existing transform into this node before it can run.";
  }
  if (missingRequired.includes("mapping_id")) {
    return "Choose an ontology mapping before this step can materialize entities.";
  }
  if (missingRequired.includes("entity_type_name")) {
    return "Choose the entity type this resolution step should reconcile.";
  }
  return `Finish ${missingRequired.map(humanConfigKey).join(", ")} before this step can run.`;
}

function declaredInputAssets(
  graphNode?: ManagedPipelineGraphNode | null,
): DisplayAsset[] {
  return (graphNode?.declared_inputs ?? []).map((asset, index) =>
    assetToDisplay(asset, `declared-input-${index}`),
  );
}

export function resolvedInputAssets({
  definition,
  node,
  graphNode,
  graphNodesByKey,
  translate,
}: {
  definition?: ManagedPipelineDefinition;
  node: ManagedPipelineNodeRead;
  graphNode?: ManagedPipelineGraphNode | null;
  graphNodesByKey?: Map<string, ManagedPipelineGraphNode>;
  translate: I18nContextValue["t"];
}): DisplayAsset[] {
  if (definition && graphNodesByKey) {
    const resolved = resolvedPipelineInputs({
      definition,
      node,
      graphNode,
      graphNodesByKey,
    });
    if (resolved.length > 0) {
      // A step can read one upstream twice (a Predict step's input and its context).
      return resolved.map((input, index) => ({
        key: `runtime-input-${index}-${input.upstreamNodeKey}`,
        label: input.outputLabel,
        assetKind: input.assetKind ?? "primitive_asset_bundle",
        detail: translate("from {upstream}", { upstream: input.upstreamLabel }),
      }));
    }
  }
  return declaredInputAssets(graphNode);
}

export function runAfterStepLabels(
  definition: ManagedPipelineDefinition | undefined,
  node: ManagedPipelineNodeRead,
): string[] {
  if (!definition) return [];
  const byKey = new Map(definition.nodes.map((item) => [item.node_key, item]));
  return runAfterKeysFromPipelineNode(node).map((nodeKey) => {
    const upstream = byKey.get(nodeKey);
    return upstream?.display_name || nodeKey;
  });
}

export function declaredOutputAssets(
  graphNode?: ManagedPipelineGraphNode | null,
): DisplayAsset[] {
  if (!graphNode?.declared_output) return [];
  return [assetToDisplay(graphNode.declared_output, "declared-output")];
}

function assetToDisplay(
  asset: ManagedPipelineDeclaredAsset,
  key: string,
): DisplayAsset {
  return {
    key,
    label: asset.display_name || asset.role || assetKindLabel(asset.asset_kind),
    assetKind: asset.asset_kind,
    assetId: asset.asset_id ?? null,
    detail: columnDetail(asset.column_count),
  };
}

export function portAssets(
  ports: ManagedPipelineNodePort[],
  translate: I18nContextValue["t"],
): DisplayAsset[] {
  return ports.map((port) => ({
    key: port.key,
    label: port.label,
    assetKind: port.asset_kind,
    detail: port.cardinality === "many" ? translate("one or more") : null,
    required: port.required,
  }));
}

/** Required settings the step still lacks, by config key. */
export function missingRequiredConfig(
  node: Pick<ManagedPipelineNodeRead, "config">,
  requiredKeys: string[] | null | undefined,
): string[] {
  return (requiredKeys ?? []).filter((key) => !hasConfigValue(node.config?.[key]));
}

export function hasConfigValue(value: unknown): boolean {
  if (value === null || value === undefined) return false;
  if (typeof value === "string") return value.trim().length > 0;
  if (Array.isArray(value)) return value.length > 0;
  return true;
}

function columnDetail(columnCount: number | null): string | null {
  if (columnCount === null || columnCount === undefined) return null;
  return `${columnCount.toLocaleString(getActiveLocale())} columns`;
}

/** Same names the canvas uses on its output pills. */
export function assetKindLabel(kind: string): string {
  return outputPillLabel(kind, kind);
}

export function humanConfigKey(key: string): string {
  return key
    .replace(/^config\./, "")
    .replace(/^credentials\./, "")
    .replace(/_id$/, "")
    .replace(/_/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function schemaFieldLabels(
  schema: Record<string, unknown> | undefined,
): string[] {
  const fields: string[] = [];
  const properties = schemaProperties(schema);
  for (const [key, value] of Object.entries(properties)) {
    const nested = schemaProperties(value);
    const nestedKeys = Object.keys(nested);
    if (nestedKeys.length === 0) {
      fields.push(key);
      continue;
    }
    fields.push(...nestedKeys.map((nestedKey) => `${key}.${nestedKey}`));
  }
  return fields;
}

function schemaProperties(value: unknown): Record<string, unknown> {
  if (!value || typeof value !== "object" || Array.isArray(value)) return {};
  const properties = (value as Record<string, unknown>).properties;
  if (
    !properties ||
    typeof properties !== "object" ||
    Array.isArray(properties)
  ) {
    return {};
  }
  return properties as Record<string, unknown>;
}

export function providerStatusLabels(
  status: Record<string, unknown> | null | undefined,
): string[] {
  if (!status) return [];
  return Object.entries(status).map(
    ([key, value]) => `${key}: ${String(value)}`,
  );
}
