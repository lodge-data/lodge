import {
  PIPELINE_DOWNSTREAM_CONSUMER_KINDS,
  PIPELINE_UPSTREAM_PRODUCER_KINDS,
  type ManagedPipelineDefinition,
  type ManagedPipelineDependencySpec,
  type ManagedPipelineNodeRead,
  type ManagedPipelineNodeSpec,
} from "./api";
import { configString, nodeSpecs, UPSTREAM_KEY, UPSTREAM_KEYS } from "./pipelineNodeSpecCore";

export function upstreamKeysFromConfig(config: Record<string, unknown>): string[] {
  const out: string[] = [];
  const single = configString(config, UPSTREAM_KEY);
  if (single) out.push(single);
  const many = config[UPSTREAM_KEYS];
  if (Array.isArray(many)) {
    for (const item of many) {
      if (typeof item === "string" && item.trim()) out.push(item.trim());
    }
  }
  return [...new Set(out)];
}

function dependencyKeysFromNode(
  node: Pick<ManagedPipelineNodeRead | ManagedPipelineNodeSpec, "dependencies">,
): string[] {
  return [
    ...new Set(
      (node.dependencies ?? [])
        .map((dependency) => dependency.node_key.trim())
        .filter(Boolean),
    ),
  ];
}

export function inputDependencyKeysForNode(
  node: Pick<
    ManagedPipelineNodeRead | ManagedPipelineNodeSpec,
    "config" | "dependencies" | "node_type"
  >,
): string[] {
  const configKeys = upstreamKeysFromConfig(
    (node.config ?? {}) as Record<string, unknown>,
  );
  if (configKeys.length > 0) return configKeys;
  if (
    (PIPELINE_DOWNSTREAM_CONSUMER_KINDS as readonly string[]).includes(
      node.node_type,
    )
  ) {
    return dependencyKeysFromNode(node);
  }
  return [];
}

function graphPredecessorKeysFromNode(
  node: Pick<
    ManagedPipelineNodeRead | ManagedPipelineNodeSpec,
    "config" | "dependencies"
  >,
): string[] {
  return [
    ...new Set([
      ...dependencyKeysFromNode(node),
      ...upstreamKeysFromConfig((node.config ?? {}) as Record<string, unknown>),
    ]),
  ];
}

export function upsertDependency(
  deps: ManagedPipelineDependencySpec[],
  upstreamNodeKey: string,
): ManagedPipelineDependencySpec[] {
  if (deps.some((dep) => dep.node_key === upstreamNodeKey)) return deps;
  return [
    ...deps,
    {
      node_key: upstreamNodeKey,
      required: true,
      on_failure: "stop_downstream",
      include_upstream: false,
    },
  ];
}

export function syncInputDependencies(
  currentDependencies: ManagedPipelineDependencySpec[],
  previousInputKeys: string[],
  nextInputKeys: string[],
): ManagedPipelineDependencySpec[] {
  const previousInputs = new Set(previousInputKeys);
  const nextInputs = new Set(nextInputKeys);
  let nextDependencies = currentDependencies.filter((dependency) => {
    const depKey = dependency.node_key.trim();
    return !previousInputs.has(depKey) || nextInputs.has(depKey);
  });
  for (const inputKey of nextInputKeys) {
    nextDependencies = upsertDependency(nextDependencies, inputKey);
  }
  return nextDependencies;
}

export function wouldCreateCycle(
  nodes: ManagedPipelineNodeSpec[],
  sourceNodeKey: string,
  targetNodeKey: string,
): boolean {
  const queue = [sourceNodeKey];
  const seen = new Set<string>();
  while (queue.length > 0) {
    const current = queue.shift()!;
    if (current === targetNodeKey) return true;
    if (seen.has(current)) continue;
    seen.add(current);
    const node = nodes.find((candidate) => candidate.node_key === current);
    if (node) queue.push(...graphPredecessorKeysFromNode(node));
  }
  return false;
}

function transitiveDescendants(
  definition: ManagedPipelineDefinition,
  rootKey: string,
): Set<string> {
  const descendants = new Set<string>();
  const queue: string[] = [rootKey];
  while (queue.length > 0) {
    const current = queue.shift()!;
    for (const node of definition.nodes) {
      if (descendants.has(node.node_key)) continue;
      if (graphPredecessorKeysFromNode(node).includes(current)) {
        descendants.add(node.node_key);
        queue.push(node.node_key);
      }
    }
  }
  return descendants;
}

export function upstreamKeysFromPipelineNode(
  node: Pick<
    ManagedPipelineNodeRead | ManagedPipelineNodeSpec,
    "config" | "dependencies" | "node_type"
  >,
): string[] {
  return inputDependencyKeysForNode(node);
}

export function runAfterKeysFromPipelineNode(
  node: Pick<
    ManagedPipelineNodeRead | ManagedPipelineNodeSpec,
    "config" | "dependencies" | "node_type"
  >,
): string[] {
  const inputKeys = new Set(inputDependencyKeysForNode(node));
  return dependencyKeysFromNode(node).filter((key) => !inputKeys.has(key));
}

export function eligibleRunAfterNodes(
  definition: ManagedPipelineDefinition,
  node: ManagedPipelineNodeRead | ManagedPipelineNodeSpec,
): ManagedPipelineNodeRead[] {
  const nodes = nodeSpecs(definition);
  const current = nodes.find(
    (candidate) => candidate.node_key === node.node_key,
  );
  if (!current) return [];
  return definition.nodes.filter((candidate) => {
    if (candidate.node_key === current.node_key) return false;
    return !wouldCreateCycle(nodes, candidate.node_key, current.node_key);
  });
}

/**
 * Candidate upstream nodes for ``downstream``. Filters to recognized
 * producer kinds and excludes the downstream itself plus any node that
 * already depends (transitively) on the downstream — selecting one of
 * those would form a cycle that the backend validator would reject.
 */
export function eligibleUpstreamNodes(
  definition: ManagedPipelineDefinition,
  downstream: ManagedPipelineNodeRead,
): ManagedPipelineNodeRead[] {
  const producerKinds = PIPELINE_UPSTREAM_PRODUCER_KINDS as readonly string[];
  const descendants = transitiveDescendants(definition, downstream.node_key);
  return definition.nodes.filter(
    (node) =>
      node.node_key !== downstream.node_key &&
      !descendants.has(node.node_key) &&
      producerKinds.includes(node.node_type),
  );
}
