import type {
  ManagedPipelineNodeRead,
  ManagedPipelineTriggerRead,
} from "../api";
import { NODE_WIDTH, type PipelineRFNode } from "./types";

/** Height of a start-condition node: its header plus one condition row. */
export const START_CONDITION_HEIGHT = 80;

export function triggerTargetKeys(
  trigger: ManagedPipelineTriggerRead,
  roots: string[],
  nodesByKey: Map<string, ManagedPipelineNodeRead>,
): string[] {
  const configured =
    trigger.config?.start_node_keys ?? trigger.config?.target_node_keys;
  if (Array.isArray(configured)) {
    const keys = [...new Set(configured.map(String))].filter((key) =>
      nodesByKey.has(key),
    );
    // An empty scope runs the whole pipeline at run time, so it is drawn
    // starting every root rather than starting nothing.
    if (keys.length > 0) return keys;
    return roots;
  }

  // Starts that follow a connection, and schedules still carrying a legacy
  // connection label, begin at that connection's steps, matching runtime
  // dispatch. Every other start without an explicit scope starts every root.
  if (
    ["connector_completion", "connector_event", "stream", "interval", "cron"].includes(
      trigger.trigger_type,
    )
  ) {
    const connectorId = String(trigger.config?.connector_id ?? "").trim();
    if (connectorId) {
      const matchingRoots = [...nodesByKey.keys()].filter((key) => {
        const node = nodesByKey.get(key);
        return (
          node?.node_type === "connector_sync" &&
          String(node.config?.connector_id ?? "").trim() === connectorId
        );
      });
      if (matchingRoots.length > 0) return matchingRoots;
    }
  }

  return roots;
}

export function triggerPosition(
  trigger: ManagedPipelineTriggerRead,
): { x: number; y: number } | null {
  const position = trigger.config?.canvas_position;
  if (
    position === null ||
    typeof position !== "object" ||
    Array.isArray(position)
  ) {
    return null;
  }
  const x = (position as Record<string, unknown>).x;
  const y = (position as Record<string, unknown>).y;
  return typeof x === "number" && typeof y === "number" ? { x, y } : null;
}

export function triggerCanvasNode(
  trigger: ManagedPipelineTriggerRead,
  position: { x: number; y: number },
): PipelineRFNode {
  const node = {
    id: trigger.id,
    definition_id: trigger.definition_id,
    project_id: trigger.project_id,
    node_key: `trigger:${trigger.id}`,
    node_type: "external_webhook",
    display_name: trigger.display_name,
    config: trigger.config,
    dependencies: [],
    position,
    enabled: trigger.enabled,
  } as unknown as ManagedPipelineNodeRead;
  return {
    id: node.node_key,
    type: "pipeline",
    position,
    width: NODE_WIDTH,
    height: START_CONDITION_HEIGHT,
    draggable: true,
    connectable: true,
    data: {
      projectId: trigger.project_id,
      node,
      trigger,
      graphNode: null,
      runNode: null,
      nodeTypeDefinition: null,
      connectorType: null,
      transformOperationKind: null,
      inputLabels: [],
      outputLabels: [],
      onSelect: () => undefined,
    },
  };
}
