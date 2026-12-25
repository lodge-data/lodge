import type { TransformSummary } from "@/modules/transforms/api";
import {
  PythonLogo,
  SqlLogo,
} from "@/modules/workspace/runtimeLogos";

import type {
  ManagedPipelineDefinition,
  ManagedPipelineGraphNode,
  ManagedPipelineNodeRead,
} from "../api";
import { upstreamKeysFromPipelineNode } from "../pipelineDefinitionMutations";
import { defineSourceText } from "@/lib/i18n";

export interface PipelineRuntimeInput {
  nodeKey: string;
  inputName: string;
  displayName: string;
  nodeType: string;
  assetKind: string;
  assetLabel: string;
}

export function pipelineRuntimeInputs(
  definition: ManagedPipelineDefinition,
  node: ManagedPipelineNodeRead,
  graphNode?: ManagedPipelineGraphNode | null,
  transform?: TransformSummary | null,
): PipelineRuntimeInput[] {
  const upstreamKeys = upstreamKeysFromPipelineNode(node);
  const inputBindings = inputBindingsFromNodeConfig(node.config);
  const nodesByKey = new Map(
    definition.nodes.map((candidate) => [candidate.node_key, candidate]),
  );
  return upstreamKeys.map((nodeKey, index) => {
    const upstream = nodesByKey.get(nodeKey);
    const declared = graphNode?.declared_inputs?.[index] ?? null;
    const binding = inputBindings.find(
      (candidate) => candidate.upstreamNodeKey === nodeKey,
    );
    const transformInput = transform?.inputs?.[index] ?? null;
    return {
      nodeKey,
      inputName:
        binding?.inputName ||
        cleanInputName(transformInput?.name) ||
        runtimeInputName(nodeKey, index),
      displayName: upstream?.display_name || nodeKey,
      nodeType: upstream?.node_type || "pipeline step",
      assetKind:
        binding?.assetKind ||
        cleanInputName(transformInput?.kind) ||
        declared?.asset_kind ||
        "primitive_asset_bundle",
      assetLabel: declared?.display_name || nodeKey,
    };
  });
}

interface PipelineInputBinding {
  upstreamNodeKey: string;
  inputName: string | null;
  assetKind: string | null;
}

function inputBindingsFromNodeConfig(
  config: Record<string, unknown> | null | undefined,
): PipelineInputBinding[] {
  const raw = config?.input_bindings;
  if (!Array.isArray(raw)) return [];
  return raw.flatMap((item) => {
    if (!item || typeof item !== "object" || Array.isArray(item)) return [];
    const record = item as Record<string, unknown>;
    const upstreamNodeKey = cleanInputName(record.upstream_node_key);
    if (!upstreamNodeKey) return [];
    return [
      {
        upstreamNodeKey,
        inputName: cleanInputName(record.input_name),
        assetKind: cleanInputName(record.asset_kind),
      },
    ];
  });
}

function cleanInputName(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value.trim() : null;
}

function runtimeInputName(upstreamNodeKey: string, index: number): string {
  let candidate = upstreamNodeKey
    .replace(/[^A-Za-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .toLowerCase();
  if (!candidate) candidate = `input_${index + 1}`;
  if (!/^[A-Za-z]/.test(candidate)) candidate = `input_${candidate}`;
  return candidate.slice(0, 64);
}

export function humanNodeType(value: string): string {
  return humanize(value.replace(/_sync$/, ""));
}

export function humanAssetKind(value: string): string {
  if (value === "primitive_asset_bundle") return "primitive assets";
  if (value === "datatable") return "DataTable";
  if (value === "document") return "Document";
  return humanize(value);
}

export function humanize(value: string | null | undefined): string {
  if (!value) return defineSourceText("Transform");
  return value
    .split("_")
    .map((segment) => segment.charAt(0).toUpperCase() + segment.slice(1))
    .join(" ");
}

export function matchingTransforms(
  transforms: TransformSummary[],
  operationKind: string | null,
  transformKind?: string | null,
): TransformSummary[] {
  if (!operationKind) return transforms;
  return transforms.filter((transform) =>
    transformMatchesShell(transform, operationKind, transformKind ?? null),
  );
}

export function transformMatchesShell(
  transform: TransformSummary,
  operationKind: string | null,
  transformKind: string | null,
): boolean {
  if (operationKind && transform.operation_kind !== operationKind) return false;
  if (transformKind && transform.kind !== transformKind) return false;
  return true;
}

export function transformRuntimeLogo(kind: string | null | undefined) {
  if (kind === "python") return PythonLogo;
  return SqlLogo;
}

export function transformTypeLabel(
  transformKind: string | null | undefined,
  operationKind: string | null | undefined,
  operationLabel: string | null | undefined,
): string {
  if (operationKind === "code") {
    if (transformKind === "sql") return defineSourceText("SQL");
    if (transformKind === "python") return defineSourceText("Python");
  }
  return operationLabel ?? humanize(operationKind);
}

export function uniqueTransformDisplayName(
  transforms: TransformSummary[],
  baseName: string,
): string {
  const used = new Set(transforms.map((transform) => transform.display_name));
  if (!used.has(baseName)) return baseName;
  for (let index = 2; index < 1000; index += 1) {
    const candidate = `${baseName} ${index}`;
    if (!used.has(candidate)) return candidate;
  }
  return `${baseName} ${Date.now()}`;
}

export function recordFromUnknown(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}
