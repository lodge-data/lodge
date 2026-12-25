import type {
  ManagedPipelineDefinition,
  ManagedPipelineNodeRead,
  ManagedPipelineTriggerRead,
  ManagedPipelineTriggerSpec,
} from "@/modules/pipelines/api";
import { triggerTargetKeys } from "../pipelineCanvas/triggerNodes";
import { defineSourceText } from "@/lib/i18n";
import { uniquePipelineNodeKey } from "../pipelineNodeSpecCore";

export function triggerToSpec(
  trigger: ManagedPipelineTriggerRead,
): ManagedPipelineTriggerSpec {
  return {
    trigger_key: trigger.trigger_key,
    trigger_type: trigger.trigger_type,
    display_name: trigger.display_name,
    config: { ...(trigger.config ?? {}) },
    enabled: trigger.enabled,
    next_fire_at: trigger.next_fire_at,
  };
}

/** The schedule a start condition gets when it becomes a calendar schedule. */
const DEFAULT_DAILY_CRON = "0 9 * * *";

export function configForTriggerType(
  trigger: ManagedPipelineTriggerRead,
  triggerType: string,
): Record<string, unknown> {
  if (trigger.trigger_type === triggerType)
    return { ...(trigger.config ?? {}) };
  const shared = sharedCanvasConfig(trigger.config ?? {});
  if (triggerType === "webhook") {
    return {
      ...shared,
      payload_schema: {
        type: "object",
        properties: {},
        additionalProperties: true,
      },
      test_payload: {},
      rate_limit_per_minute: 120,
    };
  }
  if (triggerType === "interval") return { ...shared, interval_minutes: 60 };
  if (triggerType === "cron") {
    return {
      ...shared,
      schedule: DEFAULT_DAILY_CRON,
      timezone: "UTC",
    };
  }
  return shared;
}

export function isTriggerCanvasNodeKey(nodeKey: string): boolean {
  return nodeKey.startsWith("trigger:");
}

export function setTriggerCanvasPosition(
  triggers: ManagedPipelineTriggerRead[],
  canvasNodeKey: string,
  position: { x: number; y: number },
): ManagedPipelineTriggerSpec[] {
  return updateTriggerConfig(triggers, canvasNodeKey, (config) => ({
    ...config,
    canvas_position: {
      x: Math.round(position.x),
      y: Math.round(position.y),
    },
  }));
}

function updateTriggerConfig(
  triggers: ManagedPipelineTriggerRead[],
  canvasNodeKey: string,
  update: (
    config: Record<string, unknown>,
    trigger: ManagedPipelineTriggerRead,
  ) => Record<string, unknown>,
): ManagedPipelineTriggerSpec[] {
  const id = canvasNodeKey.replace(/^trigger:/, "");
  if (!triggers.some((trigger) => trigger.id === id)) {
    throw new Error(defineSourceText("Trigger node is no longer available"));
  }
  return triggers.map((trigger) => {
    const spec = triggerToSpec(trigger);
    return trigger.id === id
      ? { ...spec, config: update({ ...(spec.config ?? {}) }, trigger) }
      : spec;
  });
}

function sharedCanvasConfig(
  config: Record<string, unknown>,
): Record<string, unknown> {
  const shared: Record<string, unknown> = {};
  if (Array.isArray(config.start_node_keys)) {
    shared.start_node_keys = config.start_node_keys.map(String);
  } else if (Array.isArray(config.target_node_keys)) {
    shared.target_node_keys = config.target_node_keys.map(String);
  }
  const position = config.canvas_position;
  if (
    position !== null &&
    typeof position === "object" &&
    !Array.isArray(position)
  ) {
    shared.canvas_position = { ...(position as Record<string, unknown>) };
  }
  return shared;
}

export function changeTriggerTarget(
  triggers: ManagedPipelineTriggerRead[],
  nodes: ManagedPipelineNodeRead[],
  key: string,
  target: string,
  connect: boolean,
) {
  const roots = nodes
    .filter((node) => !(node.dependencies ?? []).length)
    .map((node) => node.node_key);
  const byKey = new Map(nodes.map((node) => [node.node_key, node]));
  return updateTriggerConfig(triggers, key, (config, trigger) => {
    const current = triggerTargetKeys(trigger, roots, byKey);
    const startNodeKeys = connect
      ? [...new Set([...current, target])]
      : current.filter((value) => value !== target);
    // No steps would start the whole pipeline, which the canvas cannot show.
    if (startNodeKeys.length === 0) {
      throw new Error(
        defineSourceText(
          "A start condition has to start at least one step. Remove the start condition instead.",
        ),
      );
    }
    const next: Record<string, unknown> = {
      ...config,
      start_node_keys: startNodeKeys,
    };
    delete next.target_node_keys;
    return next;
  });
}

/**
 * A start condition that is not saved yet: a daily schedule with no steps
 * chosen, under a key no other condition of the pipeline uses.
 */
export function newStartCondition(
  definition: Pick<
    ManagedPipelineDefinition,
    "id" | "project_id" | "triggers"
  >,
  position: { x: number; y: number } | null,
): ManagedPipelineTriggerRead {
  return {
    id: "",
    definition_id: definition.id,
    project_id: definition.project_id,
    trigger_key: uniquePipelineNodeKey(
      "start",
      definition.triggers.map((item) => item.trigger_key),
    ),
    trigger_type: "cron",
    display_name: "",
    config: {
      schedule: DEFAULT_DAILY_CRON,
      start_node_keys: [],
      ...(position
        ? {
            canvas_position: {
              x: Math.round(position.x),
              y: Math.round(position.y),
            },
          }
        : {}),
    },
    enabled: true,
    last_fire_at: null,
    next_fire_at: null,
    created_at: "",
    updated_at: "",
  };
}

/** Every start condition as specs except the removed one. */
export function specsWithoutTrigger(
  triggers: ManagedPipelineTriggerRead[],
  triggerKey: string,
): ManagedPipelineTriggerSpec[] {
  return triggers
    .filter((trigger) => trigger.trigger_key !== triggerKey)
    .map(triggerToSpec);
}
