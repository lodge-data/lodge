import type { ConnectorFieldSchema, ConnectorSchema } from "@/api/types";
import type { useI18n } from "@/lib/i18n";

import type { ManagedPipelineNodeTypeDefinition } from "../api";

/** The node config key naming the folder a step's new outputs land in. It is
 * edited only through the step's "Saves to" folder picker. */
export const STEP_OUTPUT_FOLDER_KEY = "output_folder_id";

// Config keys the runtime sets and reads but operators should never hand-edit
// as raw fields. They are kept in the saved config (we never strip them) but
// hidden from the form.
const INTERNAL_CONFIG_KEYS = new Set<string>([
  "upstream_node_key",
  "configuration_required",
  "missing_config",
  "static_input_assets",
  "prompt_overrides",
  "published_only",
  "settings",
  STEP_OUTPUT_FOLDER_KEY,
]);

/** Class for the compact selects inspector pickers render. */
export const COMPACT_SELECT_CLASS =
  "h-8 w-full min-w-0 rounded border border-input bg-background px-2 text-xs";

export function triggerBinding(path: string): { $trigger: string } {
  return { $trigger: path };
}

/** The trigger payload field a `{"$trigger": "<path>"}` config value is bound to. */
export function triggerBindingPath(value: unknown): string | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const entries = Object.entries(value as Record<string, unknown>);
  if (entries.length !== 1 || entries[0][0] !== "$trigger") return null;
  return typeof entries[0][1] === "string" ? entries[0][1] : null;
}

/** How a setting bound to the trigger's `path` field reads to an operator. */
export function triggerBindingLabel(path: string, i18nT: ReturnType<typeof useI18n>["t"]): string {
  return i18nT("From the trigger's {value0} field", { value0: path });
}

/**
 * Build the operator-facing subset of a node type's `draft_config_schema`.
 * Reference ids and internal bookkeeping keys are excluded because they need
 * pickers or are runtime-managed; everything else surfaces as an editable
 * field. Returns null when nothing is editable.
 */
export function editableConfigSchema(
  raw: Record<string, unknown> | undefined,
): ConnectorSchema | null {
  const properties = schemaProperties(raw);
  const editable = Object.entries(properties).filter(([key, field]) =>
    isEditableField(key, field),
  );
  if (editable.length === 0) return null;
  const editableKeys = new Set(editable.map(([key]) => key));
  const required = Array.isArray(raw?.required)
    ? (raw!.required as unknown[]).filter(
        (key): key is string => typeof key === "string" && editableKeys.has(key),
      )
    : [];
  return {
    type: "object",
    properties: Object.fromEntries(editable),
    required,
  };
}

export function hasEditableConfig(
  nodeTypeDefinition: ManagedPipelineNodeTypeDefinition | null | undefined,
): boolean {
  return editableConfigSchema(nodeTypeDefinition?.draft_config_schema) !== null;
}

function isEditableField(key: string, field: ConnectorFieldSchema): boolean {
  if (INTERNAL_CONFIG_KEYS.has(key)) return false;
  // Reference ids render only through a guided picker - never free text.
  if (key.endsWith("_id") || field.format === "uuid") {
    return Boolean(field["x-lodge-picker"]);
  }
  // Object fields render through a guided picker (e.g. linked_to), or as
  // nested fields when every declared sub-field is a plain value.
  if (field.type === "object") {
    return Boolean(field["x-lodge-picker"]) || isPlainFieldGroup(field);
  }
  return ["string", "number", "integer", "boolean", "array"].includes(field.type);
}

const PLAIN_TYPES = new Set(["string", "number", "integer", "boolean"]);

/** An object whose declared sub-fields are all plain, non-reference values. */
export function isPlainFieldGroup(field: ConnectorFieldSchema): boolean {
  const children = Object.entries(field.properties ?? {});
  return (
    children.length > 0 &&
    children.every(
      ([key, child]) =>
        PLAIN_TYPES.has(child.type) && !key.endsWith("_id") && child.format !== "uuid",
    )
  );
}

function schemaProperties(
  raw: Record<string, unknown> | undefined,
): Record<string, ConnectorFieldSchema> {
  if (!raw || typeof raw !== "object") return {};
  const properties = raw.properties;
  if (!properties || typeof properties !== "object" || Array.isArray(properties)) {
    return {};
  }
  return properties as Record<string, ConnectorFieldSchema>;
}
