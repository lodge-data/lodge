import { createContext, useContext } from "react";

import type { ManagedPipelineDefinition } from "../api";
import { isRecord } from "../pipelineOutputPreviews";

/** The pipeline and step a config form edits. Pickers that choose among the
 *  pipeline's own parts (an earlier step, a trigger field) read it; forms that
 *  are not editing a step, such as run inputs, leave it unset. */
export interface PipelineStepContextValue {
  definition: ManagedPipelineDefinition;
  nodeKey: string;
}

export const PipelineStepContext = createContext<PipelineStepContextValue | null>(null);

export function usePipelineStep(): PipelineStepContextValue | null {
  return useContext(PipelineStepContext);
}

/** The trigger payload fields this step can bind to, or [] outside a step. */
export function useTriggerFields(): string[] {
  const step = usePipelineStep();
  return step ? triggerPayloadFields(step.definition) : [];
}

/** Every field a webhook trigger's payload declares, as `$trigger` paths
 *  (nested objects flatten to dotted paths), sorted and de-duplicated. */
export function triggerPayloadFields(definition: ManagedPipelineDefinition): string[] {
  const fields = new Set<string>();
  for (const trigger of definition.triggers ?? []) {
    if (trigger.trigger_type !== "webhook") continue;
    collectPaths(trigger.config?.payload_schema, "", fields);
  }
  return [...fields].sort();
}

function collectPaths(schema: unknown, prefix: string, into: Set<string>): void {
  if (!isRecord(schema) || !isRecord(schema.properties)) return;
  for (const [name, child] of Object.entries(schema.properties)) {
    const path = prefix ? `${prefix}.${name}` : name;
    if (isRecord(child) && child.type === "object" && isRecord(child.properties)) {
      collectPaths(child, path, into);
    } else {
      into.add(path);
    }
  }
}
