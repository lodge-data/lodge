import {
  type ManagedPipelineDefinition,
  type ManagedPipelineNodeTypeDefinition,
  type ManagedPipelineNodeSpec,
} from "./api";
import { nodeSpecs, uniquePipelineNodeKey } from "./pipelineNodeSpecCore";

interface PipelineNodePosition {
  x: number;
  y: number;
}

function stackedNodePosition(
  x: number,
  nodes: ManagedPipelineNodeSpec[],
): PipelineNodePosition {
  return { x, y: 120 * Math.max(0, nodes.length) };
}

function nodePosition(
  explicit: PipelineNodePosition | null | undefined,
  fallback: PipelineNodePosition,
): Record<string, unknown> {
  const position = explicit ?? fallback;
  return { x: position.x, y: position.y };
}

export function appendPipelineRegistryNode(
  definition: ManagedPipelineDefinition,
  nodeType: ManagedPipelineNodeTypeDefinition,
  options: {
    position?: PipelineNodePosition | null;
  } = {},
): ManagedPipelineNodeSpec[] {
  const nodes = nodeSpecs(definition);
  const existingKeys = nodes.map((node) => node.node_key);
  const concreteFragment =
    nodeType.concrete_type ??
    nodeType.key.split(":").slice(1).join("_") ??
    nodeType.node_type;
  const prefix =
    nodeType.category === "connector"
      ? "sync"
      : nodeType.category === "transform" || nodeType.category === "function"
        ? "run"
        : nodeType.node_type.replace(/_run$|_materialization$/g, "");
  return [
    ...nodes,
    {
      node_key: uniquePipelineNodeKey(
        `${prefix}_${concreteFragment}`,
        existingKeys,
      ),
      node_type: nodeType.node_type,
      display_name: nodeType.label,
      config: { ...(nodeType.default_config ?? {}) },
      dependencies: [],
      position: nodePosition(options.position, stackedNodePosition(320, nodes)),
      enabled: false,
    },
  ];
}
