import {
  PIPELINE_DOWNSTREAM_CONSUMER_KINDS,
  PIPELINE_UPSTREAM_PRODUCER_KINDS,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeSpec,
} from "./api";
import {
  inputDependencyKeysForNode,
  syncInputDependencies,
  upsertDependency,
  upstreamKeysFromPipelineNode,
  wouldCreateCycle,
} from "./pipelineDependencyGraph";
import {
  nodeSpecs,
  STATIC_INPUT_ASSETS,
  UPSTREAM_KEY,
  UPSTREAM_KEYS,
} from "./pipelineNodeSpecCore";
import { defineSourceText } from "@/lib/i18n";


export interface PipelineStaticInputAsset {
  asset_kind: string;
  asset_id: string;
  display_name?: string;
}

/**
 * Replace ``nodeKey``'s ``upstream_node_key`` and keep the dependency
 * edge in sync. Passing ``null`` clears both halves of the link.
 *
 * Returns a new node-spec array suitable for ``updateManagedPipelineDefinition``.
 * Throws when the consumer kind does not accept ``upstream_node_key``
 * so the inspector can't write
 * a payload the backend would reject.
 */
export function setUpstreamNodeKey(
  definition: ManagedPipelineDefinition,
  nodeKey: string,
  upstreamNodeKey: string | null,
): ManagedPipelineNodeSpec[] {
  return setPipelineNodeUpstreamKeys(
    definition,
    nodeKey,
    upstreamNodeKey ? [upstreamNodeKey] : [],
  );
}

export function setPipelineNodeUpstreamKeys(
  definition: ManagedPipelineDefinition,
  nodeKey: string,
  upstreamNodeKeys: string[],
): ManagedPipelineNodeSpec[] {
  const nodes = nodeSpecs(definition);
  const target = nodes.find((node) => node.node_key === nodeKey);
  if (!target) throw new Error(defineSourceText("No pipeline node named {value0}", { value0: nodeKey }));
  const previousInputKeys = upstreamKeysFromPipelineNode(target);
  const upstreamKeys = [
    ...new Set(upstreamNodeKeys.map((key) => key.trim()).filter(Boolean)),
  ];
  if (upstreamKeys.includes(nodeKey)) {
    throw new Error(defineSourceText("A pipeline step cannot depend on itself."));
  }

  const producerKinds = PIPELINE_UPSTREAM_PRODUCER_KINDS as readonly string[];
  for (const upstream of upstreamKeys) {
    const sourceNode = nodes.find((node) => node.node_key === upstream);
    if (!sourceNode) throw new Error(defineSourceText("No pipeline node named {value0}", { value0: upstream }));
    if (!producerKinds.includes(sourceNode.node_type)) {
      throw new Error(
        defineSourceText("{value0} cannot produce pipeline data.", { value0: sourceNode.display_name ?? upstream }),
      );
    }
    if (wouldCreateCycle(nodes, upstream, nodeKey)) {
      throw new Error(
        defineSourceText("That upstream wiring would create a cycle in the pipeline DAG."),
      );
    }
  }

  const nextConfig = { ...(target.config ?? {}) } as Record<string, unknown>;
  if (
    target.node_type === "connector_sync" ||
    target.node_type === "transform_run"
  ) {
    if (upstreamKeys.length > 0) {
      nextConfig[UPSTREAM_KEYS] = upstreamKeys;
    } else {
      delete nextConfig[UPSTREAM_KEYS];
    }
    delete nextConfig[UPSTREAM_KEY];
    const rawBindings = nextConfig.input_bindings;
    if (Array.isArray(rawBindings)) {
      const upstreamSet = new Set(upstreamKeys);
      const nextBindings = rawBindings.filter(
        (binding) =>
          binding &&
          typeof binding === "object" &&
          "upstream_node_key" in binding &&
          typeof binding.upstream_node_key === "string" &&
          upstreamSet.has(binding.upstream_node_key),
      );
      if (nextBindings.length > 0) nextConfig.input_bindings = nextBindings;
      else delete nextConfig.input_bindings;
    }
  } else if (
    (PIPELINE_DOWNSTREAM_CONSUMER_KINDS as readonly string[]).includes(
      target.node_type,
    )
  ) {
    const upstream = upstreamKeys[0] ?? null;
    if (upstream) {
      nextConfig[UPSTREAM_KEY] = upstream;
    } else {
      delete nextConfig[UPSTREAM_KEY];
    }
    delete nextConfig[UPSTREAM_KEYS];
  } else {
    delete nextConfig[UPSTREAM_KEY];
    delete nextConfig[UPSTREAM_KEYS];
  }
  target.config = nextConfig;
  target.dependencies = syncInputDependencies(
    target.dependencies ?? [],
    previousInputKeys,
    upstreamKeys,
  );
  return nodes;
}

export function setPipelineNodeRunAfterKeys(
  definition: ManagedPipelineDefinition,
  nodeKey: string,
  prerequisiteNodeKeys: string[],
): ManagedPipelineNodeSpec[] {
  const nodes = nodeSpecs(definition);
  const target = nodes.find((node) => node.node_key === nodeKey);
  if (!target) throw new Error(defineSourceText("No pipeline node named {value0}", { value0: nodeKey }));
  const prerequisites = [
    ...new Set(prerequisiteNodeKeys.map((key) => key.trim()).filter(Boolean)),
  ];
  if (prerequisites.includes(nodeKey)) {
    throw new Error(defineSourceText("A pipeline step cannot depend on itself."));
  }
  for (const prerequisite of prerequisites) {
    if (!nodes.some((node) => node.node_key === prerequisite)) {
      throw new Error(defineSourceText("No pipeline node named {value0}", { value0: prerequisite }));
    }
    if (wouldCreateCycle(nodes, prerequisite, nodeKey)) {
      throw new Error(
        defineSourceText("That run order would create a cycle in the pipeline DAG."),
      );
    }
  }

  const inputKeys = new Set(inputDependencyKeysForNode(target));
  const prerequisiteSet = new Set(prerequisites);
  let nextDependencies = (target.dependencies ?? []).filter((dependency) => {
    const depKey = dependency.node_key.trim();
    return inputKeys.has(depKey) || prerequisiteSet.has(depKey);
  });
  for (const prerequisite of prerequisites) {
    nextDependencies = upsertDependency(nextDependencies, prerequisite);
  }
  target.dependencies = nextDependencies;
  return nodes;
}

export function setPipelineNodeStaticInputAssets(
  definition: ManagedPipelineDefinition,
  nodeKey: string,
  assets: PipelineStaticInputAsset[],
): ManagedPipelineNodeSpec[] {
  const nodes = nodeSpecs(definition);
  const target = nodes.find((node) => node.node_key === nodeKey);
  if (!target) throw new Error(defineSourceText("No pipeline node named {value0}", { value0: nodeKey }));

  const seen = new Set<string>();
  const normalized = assets
    .map((asset) => ({
      asset_kind: asset.asset_kind.trim(),
      asset_id: asset.asset_id.trim(),
      ...(asset.display_name?.trim()
        ? { display_name: asset.display_name.trim() }
        : {}),
    }))
    .filter((asset) => asset.asset_kind && asset.asset_id)
    .filter((asset) => {
      const key = `${asset.asset_kind}:${asset.asset_id}`;
      if (seen.has(key)) return false;
      seen.add(key);
      return true;
    });

  const nextConfig = { ...(target.config ?? {}) } as Record<string, unknown>;
  if (normalized.length > 0) nextConfig[STATIC_INPUT_ASSETS] = normalized;
  else delete nextConfig[STATIC_INPUT_ASSETS];
  target.config = nextConfig;
  return nodes;
}
