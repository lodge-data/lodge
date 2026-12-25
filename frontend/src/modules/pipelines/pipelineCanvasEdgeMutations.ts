import {
  PIPELINE_DOWNSTREAM_CONSUMER_KINDS,
  PIPELINE_UPSTREAM_PRODUCER_KINDS,
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeTypeDefinition,
  type ManagedPipelineNodeSpec,
} from "./api";
import type { ConnectorSchema } from "@/api/types";
import {
  connectorDatatableBindingFieldsFromSchema,
  reconcileConnectorBindingSelections,
} from "./connectorBindingFields";
import {
  syncInputDependencies,
  upsertDependency,
  upstreamKeysFromConfig,
  upstreamKeysFromPipelineNode,
  wouldCreateCycle,
} from "./pipelineDependencyGraph";
import {
  configString,
  nodeSpecs,
  UPSTREAM_KEY,
  UPSTREAM_KEYS,
} from "./pipelineNodeSpecCore";
import { defineSourceText } from "@/lib/i18n";


/**
 * Add a canvas-drawn dependency edge and keep the downstream node's
 * runtime wiring metadata in sync. Connector nodes use the fan-in
 * ``upstream_node_keys`` field so edges can be wait-only unless the
 * user explicitly assigns ``input_bindings``. Transform nodes also use
 * ``upstream_node_keys`` so multiple parallel evidence sources can feed
 * one merge/agent step in draw-order. Single-input materialization
 * nodes retain the legacy ``upstream_node_key`` shape.
 */
export function addPipelineCanvasEdge(
  definition: ManagedPipelineDefinition,
  sourceNodeKey: string,
  targetNodeKey: string,
  options: {
    nodeTypes?: ManagedPipelineNodeTypeDefinition[];
  } = {},
): ManagedPipelineNodeSpec[] {
  const source = sourceNodeKey.trim();
  const targetKey = targetNodeKey.trim();
  if (!source || !targetKey) throw new Error(defineSourceText("Pick a source and target step."));
  if (source === targetKey)
    throw new Error(defineSourceText("A pipeline step cannot depend on itself."));

  const nodes = nodeSpecs(definition);
  const target = nodes.find((node) => node.node_key === targetKey);
  if (!target) throw new Error(defineSourceText("No pipeline node named {value0}", { value0: targetKey }));
  if (!nodes.some((node) => node.node_key === source)) {
    throw new Error(defineSourceText("No pipeline node named {value0}", { value0: source }));
  }
  if (wouldCreateCycle(nodes, source, targetKey)) {
    throw new Error(defineSourceText("That edge would create a cycle in the pipeline DAG."));
  }

  const producerKinds = PIPELINE_UPSTREAM_PRODUCER_KINDS as readonly string[];
  const consumerKinds = PIPELINE_DOWNSTREAM_CONSUMER_KINDS as readonly string[];
  const sourceNode = nodes.find((node) => node.node_key === source)!;
  if (!producerKinds.includes(sourceNode.node_type)) {
    throw new Error(
      defineSourceText("{value0} cannot produce pipeline data.", { value0: sourceNode.display_name ?? source }),
    );
  }

  const nextConfig = { ...(target.config ?? {}) } as Record<string, unknown>;
  if (consumerKinds.includes(target.node_type)) {
    if (
      target.node_type === "connector_sync" ||
      target.node_type === "transform_run"
    ) {
      const upstreams = upstreamKeysFromConfig(nextConfig);
      if (!upstreams.includes(source)) upstreams.push(source);
      delete nextConfig[UPSTREAM_KEY];
      nextConfig[UPSTREAM_KEYS] = upstreams;
    } else {
      const existing = configString(nextConfig, UPSTREAM_KEY);
      if (!existing) {
        nextConfig[UPSTREAM_KEY] = source;
      }
      // A second edge into a single-input node is a run-after gate, not a
      // second data source. Operators configure the actual input in the
      // inspector; canvas edges can still express ordering.
    }
    target.config = nextConfig;
  }

  if (
    target.node_type === "connector_sync" &&
    typeof nextConfig.connector_id !== "string"
  ) {
    target.enabled = false;
  }
  target.dependencies = upsertDependency(target.dependencies ?? [], source);
  return autoBindConnectorRuntimeInputs(
    nodes,
    targetKey,
    options.nodeTypes ?? [],
  );
}

export function autoBindConnectorRuntimeInputs(
  nodes: ManagedPipelineNodeSpec[],
  targetNodeKey: string,
  nodeTypes: ManagedPipelineNodeTypeDefinition[],
): ManagedPipelineNodeSpec[] {
  const target = nodes.find((node) => node.node_key === targetNodeKey);
  if (!target || target.node_type !== "connector_sync") return nodes;

  const connectorType = configString(target.config, "connector_type");
  if (!connectorType) return nodes;

  const schema = connectorConfigSchemaForNodeType(connectorType, nodeTypes);
  const bindingFields = connectorDatatableBindingFieldsFromSchema(schema);
  if (bindingFields.length === 0) return nodes;

  const upstreams = upstreamKeysFromPipelineNode(target);
  if (upstreams.length === 0) return nodes;

  const current = connectorBindingSelections(target.config ?? {});
  const selections = reconcileConnectorBindingSelections(
    upstreams,
    current,
    bindingFields,
  );
  const bindings = Object.entries(selections)
    .map(([upstreamNodeKey, configField]) => ({
      upstreamNodeKey: upstreamNodeKey.trim(),
      configField: configField.trim(),
    }))
    .filter((binding) => binding.upstreamNodeKey && binding.configField);

  const nextConfig = { ...(target.config ?? {}) } as Record<string, unknown>;
  if (bindings.length > 0) {
    nextConfig.input_bindings = bindings.map((binding) => ({
      upstream_node_key: binding.upstreamNodeKey,
      asset_kind: "datatable",
      config_field: binding.configField,
    }));
  } else {
    delete nextConfig.input_bindings;
  }
  target.config = nextConfig;
  return nodes;
}

const MULTI_UPSTREAM_NODE_TYPES = new Set(["connector_sync", "transform_run"]);

/** Remove ``removedKey`` from a node's upstream config without changing the
 * config's SHAPE: plural-upstream node types keep/refresh their list, every
 * other type only ever touches the singular key. Writing the plural key onto
 * a singular-only node poisons the definition - validation then rejects all
 * updates, including deletes. */
function stripUpstreamReference(
  node: ManagedPipelineNodeSpec,
  nextConfig: Record<string, unknown>,
  removedKey: string,
): void {
  if (configString(nextConfig, UPSTREAM_KEY) === removedKey) {
    delete nextConfig[UPSTREAM_KEY];
  }
  if (MULTI_UPSTREAM_NODE_TYPES.has(node.node_type)) {
    const upstreams = upstreamKeysFromConfig(nextConfig).filter(
      (key) => key !== removedKey,
    );
    if (upstreams.length > 0) {
      nextConfig[UPSTREAM_KEYS] = upstreams;
    } else {
      delete nextConfig[UPSTREAM_KEYS];
    }
  } else if (UPSTREAM_KEYS in nextConfig) {
    // Never valid on this type; drop it rather than perpetuate the poison.
    delete nextConfig[UPSTREAM_KEYS];
  }
}

export function removePipelineCanvasEdge(
  definition: ManagedPipelineDefinition,
  sourceNodeKey: string,
  targetNodeKey: string,
): ManagedPipelineNodeSpec[] {
  const source = sourceNodeKey.trim();
  const targetKey = targetNodeKey.trim();
  const nodes = nodeSpecs(definition);
  const target = nodes.find((node) => node.node_key === targetKey);
  if (!target) throw new Error(defineSourceText("No pipeline node named {value0}", { value0: targetKey }));

  const nextConfig = { ...(target.config ?? {}) } as Record<string, unknown>;
  stripUpstreamReference(target, nextConfig, source);
  const rawBindings = nextConfig.input_bindings;
  if (Array.isArray(rawBindings)) {
    const nextBindings = rawBindings.filter(
      (binding) =>
        !(
          binding &&
          typeof binding === "object" &&
          "upstream_node_key" in binding &&
          binding.upstream_node_key === source
        ),
    );
    if (nextBindings.length > 0) nextConfig.input_bindings = nextBindings;
    else delete nextConfig.input_bindings;
  }
  target.config = nextConfig;
  target.dependencies = (target.dependencies ?? []).filter(
    (dep) => dep.node_key !== source,
  );
  return nodes;
}

export function removePipelineNodeAndEdges(
  definition: ManagedPipelineDefinition,
  nodeKey: string,
): ManagedPipelineNodeSpec[] {
  const trimmed = nodeKey.trim();
  if (!trimmed) throw new Error(defineSourceText("Select a pipeline node to remove."));
  if (!definition.nodes.some((node) => node.node_key === trimmed)) {
    throw new Error(defineSourceText("No pipeline node named {value0}", { value0: trimmed }));
  }
  // One pass. The cascade that used to run here existed to sweep up
  // operation_execute nodes left dangling by a removal; no node type cascades
  // any more, so iterating could never remove anything further.
  return cleanupRemovedNodeReferences(nodeSpecs(definition), new Set([trimmed]));
}

function cleanupRemovedNodeReferences(
  nodes: ManagedPipelineNodeSpec[],
  removed: Set<string>,
): ManagedPipelineNodeSpec[] {
  return nodes
    .filter((node) => !removed.has(node.node_key))
    .map((node) => {
      const nextConfig = { ...(node.config ?? {}) } as Record<string, unknown>;
      for (const removedKey of removed) {
        stripUpstreamReference(node, nextConfig, removedKey);
      }
      const rawBindings = nextConfig.input_bindings;
      if (Array.isArray(rawBindings)) {
        const nextBindings = rawBindings.filter(
          (binding) =>
            !(
              binding &&
              typeof binding === "object" &&
              "upstream_node_key" in binding &&
              typeof binding.upstream_node_key === "string" &&
              removed.has(binding.upstream_node_key)
            ),
        );
        if (nextBindings.length > 0) nextConfig.input_bindings = nextBindings;
        else delete nextConfig.input_bindings;
      }
      return {
        ...node,
        config: nextConfig,
        dependencies: (node.dependencies ?? []).filter(
          (dep) => !removed.has(dep.node_key),
        ),
      };
    });
}

export function updateConnectorPipelineNode(
  definition: ManagedPipelineDefinition,
  nodeKey: string,
  options: {
    displayName: string;
    enabled: boolean;
    upstreamNodeKeys: string[];
    datatableBindings: Array<{ upstreamNodeKey: string; configField: string }>;
    connectorConfig?: Record<string, unknown>;
  },
): ManagedPipelineNodeSpec[] {
  const nodes = nodeSpecs(definition);
  const target = nodes.find((node) => node.node_key === nodeKey);
  if (!target) throw new Error(defineSourceText("No pipeline node named {value0}", { value0: nodeKey }));
  if (target.node_type !== "connector_sync") {
    throw new Error(defineSourceText("{value0} is not a connector node", { value0: nodeKey }));
  }

  const nextDisplayName = options.displayName.trim();
  if (!nextDisplayName) throw new Error(defineSourceText("Connector node name is required."));

  const upstreamKeys = [
    ...new Set(
      options.upstreamNodeKeys.map((key) => key.trim()).filter(Boolean),
    ),
  ];
  if (upstreamKeys.includes(nodeKey)) {
    throw new Error(defineSourceText("A connector node cannot depend on itself."));
  }
  for (const upstream of upstreamKeys) {
    const sourceNode = nodes.find((node) => node.node_key === upstream);
    if (!sourceNode) throw new Error(defineSourceText("No pipeline node named {value0}", { value0: upstream }));
    if (
      !(PIPELINE_UPSTREAM_PRODUCER_KINDS as readonly string[]).includes(
        sourceNode.node_type,
      )
    ) {
      throw new Error(
        defineSourceText("{value0} cannot produce pipeline data.", { value0: sourceNode.display_name ?? upstream }),
      );
    }
    if (wouldCreateCycle(nodes, upstream, nodeKey)) {
      throw new Error(
        defineSourceText("That connector wiring would create a cycle in the pipeline DAG."),
      );
    }
  }

  const upstreamKeySet = new Set(upstreamKeys);
  const previousInputKeys = upstreamKeysFromPipelineNode(target);
  const usedConfigFields = new Set<string>();
  const bindings = options.datatableBindings
    .map((binding) => ({
      upstreamNodeKey: binding.upstreamNodeKey.trim(),
      configField: binding.configField.trim(),
    }))
    .filter((binding) => binding.upstreamNodeKey && binding.configField);
  for (const binding of bindings) {
    if (!upstreamKeySet.has(binding.upstreamNodeKey)) {
      throw new Error(
        defineSourceText("DataTable bindings must reference selected upstream steps."),
      );
    }
    if (usedConfigFields.has(binding.configField)) {
      throw new Error(
        defineSourceText("Each connector DataTable field can receive one upstream DataTable."),
      );
    }
    usedConfigFields.add(binding.configField);
  }

  const nextConfig = { ...(target.config ?? {}) } as Record<string, unknown>;
  if (upstreamKeys.length > 0) {
    nextConfig[UPSTREAM_KEYS] = upstreamKeys;
  } else {
    delete nextConfig[UPSTREAM_KEYS];
  }
  delete nextConfig[UPSTREAM_KEY];
  if (bindings.length > 0) {
    nextConfig.input_bindings = bindings.map((binding) => ({
      upstream_node_key: binding.upstreamNodeKey,
      asset_kind: "datatable",
      config_field: binding.configField,
    }));
  } else {
    delete nextConfig.input_bindings;
  }
  if (options.connectorConfig !== undefined) {
    nextConfig.connector_config = { ...options.connectorConfig };
  }

  target.display_name = nextDisplayName;
  target.enabled = options.enabled;
  target.config = nextConfig;
  target.dependencies = syncInputDependencies(
    target.dependencies ?? [],
    previousInputKeys,
    upstreamKeys,
  );
  return nodes;
}

function connectorBindingSelections(
  config: Record<string, unknown>,
): Record<string, string> {
  const selections: Record<string, string> = {};
  const raw = config.input_bindings;
  if (!Array.isArray(raw)) return selections;
  for (const item of raw) {
    if (!item || typeof item !== "object" || Array.isArray(item)) continue;
    const binding = item as Record<string, unknown>;
    const upstream = binding.upstream_node_key;
    const field = binding.config_field;
    if (typeof upstream === "string" && typeof field === "string") {
      selections[upstream] = field;
    }
  }
  return selections;
}

function connectorConfigSchemaForNodeType(
  connectorType: string,
  nodeTypes: ManagedPipelineNodeTypeDefinition[],
): ConnectorSchema | null {
  const nodeType = nodeTypes.find(
    (candidate) => candidate.key === `connector:${connectorType}`,
  );
  const draftProperties = recordValue(
    nodeType?.draft_config_schema?.properties,
  );
  const configSchema = recordValue(draftProperties?.config);
  if (!configSchema || configSchema.type !== "object") return null;
  const properties = recordValue(configSchema.properties);
  return {
    type: "object",
    title:
      typeof configSchema.title === "string" ? configSchema.title : undefined,
    description:
      typeof configSchema.description === "string"
        ? configSchema.description
        : undefined,
    properties: properties
      ? (properties as ConnectorSchema["properties"])
      : undefined,
    required: Array.isArray(configSchema.required)
      ? configSchema.required.filter(
          (item): item is string => typeof item === "string",
        )
      : undefined,
  };
}

function recordValue(value: unknown): Record<string, unknown> | null {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : null;
}
