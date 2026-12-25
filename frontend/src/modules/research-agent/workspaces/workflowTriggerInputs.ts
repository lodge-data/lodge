import type { ConnectorFieldSchema, ConnectorSchema } from "@/api/types";
import { triggerBindingPath } from "@/modules/pipelines/inspectors/inspectorConfigFields";
import { isRecord } from "@/modules/pipelines/pipelineOutputPreviews";
import type {
  ManagedPipelineNodeRead,
  ManagedPipelineNodeTypeDefinition,
  ManagedPipelineTriggerRead,
} from "@/modules/pipelines/api";

/** A webhook trigger whose declared inputs a person can fill in Lodge. */
export interface TriggerInputForm {
  trigger: ManagedPipelineTriggerRead;
  /** The fields the form renders, with guided pickers resolved. */
  schema: ConnectorSchema;
  /** Required fields the form cannot express (objects, untyped values). */
  unsupportedRequired: string[];
}

export type NodeTypeResolver = (
  node: ManagedPipelineNodeRead,
) => ManagedPipelineNodeTypeDefinition | null;

const SCALAR_TYPES = new Set(["string", "number", "integer", "boolean"]);

/** Every enabled webhook trigger with a payload schema, ready to render. */
export function triggerInputForms(
  triggers: ManagedPipelineTriggerRead[],
  nodes: ManagedPipelineNodeRead[],
  nodeTypeFor: NodeTypeResolver,
): TriggerInputForm[] {
  const pickers = boundPickers(nodes, nodeTypeFor);
  return triggers
    .filter(
      (trigger) =>
        trigger.enabled &&
        trigger.trigger_type === "webhook" &&
        isRecord(trigger.config.payload_schema),
    )
    .map((trigger) =>
      triggerInputForm(
        trigger,
        trigger.config.payload_schema as Record<string, unknown>,
        pickers,
      ),
    );
}

function triggerInputForm(
  trigger: ManagedPipelineTriggerRead,
  payloadSchema: Record<string, unknown>,
  pickers: Map<string, ConnectorFieldSchema["x-lodge-picker"]>,
): TriggerInputForm {
  const raw = isRecord(payloadSchema.properties) ? payloadSchema.properties : {};
  const required = Array.isArray(payloadSchema.required)
    ? payloadSchema.required.filter((key): key is string => typeof key === "string")
    : [];
  const properties: Record<string, ConnectorFieldSchema> = {};
  const unsupportedRequired: string[] = [];
  for (const [name, value] of orderedFields(raw, required)) {
    const field = isRecord(value) ? (value as unknown as ConnectorFieldSchema) : null;
    if (!field || !isRenderable(field)) {
      if (required.includes(name)) unsupportedRequired.push(name);
      continue;
    }
    const picker = field["x-lodge-picker"] ?? pickers.get(name);
    properties[name] = picker ? { ...field, "x-lodge-picker": picker } : field;
  }
  return {
    trigger,
    schema: {
      type: "object",
      properties,
      required: required.filter((name) => name in properties),
    },
    unsupportedRequired,
  };
}

/**
 * Pickers implied by where each payload field is used: a field bound with
 * `{"$trigger": "<field>"}` into a node setting that declares a guided picker
 * (a video, an entity type) gets that picker in the form too.
 */
function boundPickers(
  nodes: ManagedPipelineNodeRead[],
  nodeTypeFor: NodeTypeResolver,
): Map<string, ConnectorFieldSchema["x-lodge-picker"]> {
  const pickers = new Map<string, ConnectorFieldSchema["x-lodge-picker"]>();
  for (const node of nodes) {
    const nodeType = nodeTypeFor(node);
    const settings = nodeType?.draft_config_schema?.properties;
    if (!isRecord(settings)) continue;
    for (const [key, value] of Object.entries(node.config ?? {})) {
      const path = triggerBindingPath(value);
      const setting = settings[key];
      if (!path || !isRecord(setting)) continue;
      const picker = setting["x-lodge-picker"];
      if (typeof picker === "string" && !pickers.has(path)) {
        pickers.set(path, picker as ConnectorFieldSchema["x-lodge-picker"]);
      }
    }
  }
  return pickers;
}

/** Schema defaults, so a value the form shows as chosen is also sent. */
export function initialTriggerInputs(schema: ConnectorSchema): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(schema.properties ?? {})
      .filter(([, field]) => field.default !== undefined)
      .map(([name, field]) => [name, field.default]),
  );
}

/** Drop untouched and cleared fields so they read as absent, not empty. */
export function cleanTriggerInputs(values: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(values).filter(
      ([, value]) =>
        value !== undefined &&
        value !== "" &&
        !(Array.isArray(value) && value.length === 0),
    ),
  );
}

export function missingRequiredInputs(
  schema: ConnectorSchema,
  values: Record<string, unknown>,
): string[] {
  const cleaned = cleanTriggerInputs(values);
  return (schema.required ?? []).filter((name) => !(name in cleaned));
}

/**
 * Stored schemas lose their key order (Postgres JSONB sorts keys), so the form
 * asks for required fields first, in the order `required` lists them, then
 * the optional ones alphabetically.
 */
function orderedFields(
  properties: Record<string, unknown>,
  required: string[],
): Array<[string, unknown]> {
  const rank = (name: string) => {
    const index = required.indexOf(name);
    return index === -1 ? required.length : index;
  };
  return Object.entries(properties).sort(
    ([a], [b]) => rank(a) - rank(b) || a.localeCompare(b),
  );
}

function isRenderable(field: ConnectorFieldSchema): boolean {
  if (SCALAR_TYPES.has(field.type)) return true;
  return field.type === "array" && field.items?.type === "string";
}
