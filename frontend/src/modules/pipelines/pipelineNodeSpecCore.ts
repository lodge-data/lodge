import {
  pipelineNodeToSpec,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeSpec,
} from "./api";
import { defineSourceText } from "@/lib/i18n";


export const UPSTREAM_KEY = "upstream_node_key";
export const UPSTREAM_KEYS = "upstream_node_keys";
export const STATIC_INPUT_ASSETS = "static_input_assets";

const RETIRED_PIPELINE_NODE_TYPES = new Set([
  "ontology_materialization",
  "entity_resolution_run",
  "entity_resolution",
  "entity_resolution_entity",
]);

export function configString(
  config: Record<string, unknown> | undefined,
  key: string,
): string | null {
  const value = config?.[key];
  return typeof value === "string" && value.trim() ? value : null;
}

export function nodeSpecs(
  definition: ManagedPipelineDefinition,
): ManagedPipelineNodeSpec[] {
  const active = definition.nodes
    .filter((node) => !RETIRED_PIPELINE_NODE_TYPES.has(node.node_type))
    .map(pipelineNodeToSpec);
  const activeKeys = new Set(active.map((node) => node.node_key));
  return active.map((node) => ({
    ...node,
    dependencies: (node.dependencies ?? []).filter((dep) =>
      activeKeys.has(dep.node_key),
    ),
  }));
}

function cleanKeyFragment(value: string, fallback: string): string {
  const normalized = value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^_+|_+$/g, "");
  const fragment = normalized || fallback;
  return /^[a-z]/.test(fragment)
    ? fragment.slice(0, 96)
    : `p_${fragment}`.slice(0, 96);
}

export function uniquePipelineNodeKey(
  base: string,
  existingKeys: Iterable<string>,
): string {
  const existing = new Set(existingKeys);
  const cleaned = cleanKeyFragment(base, "node").slice(0, 120);
  if (!existing.has(cleaned)) return cleaned;
  for (let index = 2; index < 1000; index += 1) {
    const suffix = `_${index}`;
    const candidate = `${cleaned.slice(0, 128 - suffix.length)}${suffix}`;
    if (!existing.has(candidate)) return candidate;
  }
  throw new Error(defineSourceText("Unable to allocate a unique pipeline node key"));
}
