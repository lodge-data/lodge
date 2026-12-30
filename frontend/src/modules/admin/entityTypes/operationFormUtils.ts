import { defineText, type LocalizedText } from "@/lib/i18n";
import type {
  OperationEffectForm,
  OperationFormState,
  OperationParameterForm,
  OperationPropertyAssignment,
  OperationTypeSummary,
} from "@/modules/admin/entityTypes/types";

export function operationPayloadFromForm(
  form: OperationFormState,
  targetEntityType: string,
  projectId: string,
) {
  // Only an agent_task action has agent output to hold; the server refuses
  // the key on any other adapter, so switching adapters drops it.
  const { review_agent_output: reviewAgentOutput, ...policy } =
    form.approvalPolicy;
  return {
    project_id: projectId,
    name: form.name.trim(),
    display_name: form.display_name.trim() || form.name.trim(),
    target_entity_type: targetEntityType,
    parameter_schema: parameterSchemaFromInputs(form),
    allowed_source_states: form.allowedStates,
    resulting_state: form.resultingState.trim() || null,
    approval_policy: {
      ...policy,
      ...(form.executionAdapter === "agent_task" &&
      reviewAgentOutput !== undefined
        ? { review_agent_output: reviewAgentOutput }
        : {}),
      requires_approval: form.requiresApproval,
      allow_auto_execute: form.allowAutoExecute,
    },
    side_effect_kind:
      form.executionAdapter === "noop" ? "none" : form.executionAdapter,
    execution_adapter: form.executionAdapter,
    adapter_config: form.adapterConfig,
    effect_schema: effectSchemaFromForm(form),
  };
}

export function operationFormFromSummary(
  operation: OperationTypeSummary,
): OperationFormState {
  const policy = operation.approval_policy ?? {};
  return {
    name: operation.name,
    display_name: operation.display_name,
    parameterSchema: operation.parameter_schema ?? { type: "object" },
    inputs: inputFormsFromSchema(operation.parameter_schema),
    allowedStates: operation.allowed_source_states ?? [],
    resultingState: operation.resulting_state ?? "",
    executionAdapter: operation.execution_adapter || "noop",
    adapterConfig: operation.adapter_config ?? {},
    approvalPolicy: policy,
    requiresApproval: policy.requires_approval !== false,
    allowAutoExecute: policy.allow_auto_execute === true,
    effects: effectFormsFromSchema(operation.effect_schema),
  };
}

/** The key in an action's input schema that offers it under /lodge in Slack. */
export const SLACK_FORM_KEY = "x-slack-form";

export function isOfferedInSlack(form: OperationFormState): boolean {
  return isRecord(form.parameterSchema[SLACK_FORM_KEY]);
}

/** Turning it off removes the setting; an empty one asks for every input Slack can show. */
export function withSlackOffer(
  form: OperationFormState,
  offered: boolean,
): OperationFormState {
  const { [SLACK_FORM_KEY]: current, ...rest } = form.parameterSchema;
  return {
    ...form,
    parameterSchema: offered
      ? { ...rest, [SLACK_FORM_KEY]: isRecord(current) ? current : {} }
      : rest,
  };
}

export function upsertOperation(
  operations: OperationTypeSummary[],
  operation: OperationTypeSummary,
): OperationTypeSummary[] {
  if (operations.some((item) => item.id === operation.id)) {
    return operations.map((item) => (item.id === operation.id ? operation : item));
  }
  return [...operations, operation];
}

function effectSchemaFromForm(form: OperationFormState) {
  const effects = form.effects.map(effectFromForm).filter(Boolean);
  return effects.length ? { version: 1, effects } : {};
}

function effectFormsFromSchema(
  schema: OperationTypeSummary["effect_schema"],
): OperationEffectForm[] {
  return (schema?.effects ?? []).map((effect, index) =>
    effectFormFromSchema(effect, index),
  );
}

const RELATIONSHIP_EFFECT_FIELDS = [
  "kind",
  "relationship_ref",
  "relationship_type",
  "from_ref",
  "to_ref",
  "properties",
];

/**
 * The step kinds this editor can show and edit field by field, with the
 * settings its fields cover. ``effectFromForm`` writes exactly these back.
 */
const EDITABLE_EFFECT_FIELDS: Record<string, readonly string[]> = {
  update_target_properties: ["kind", "properties"],
  create_entity: ["kind", "ref", "entity_type", "canonical_name", "properties"],
  update_entity: ["kind", "entity_ref", "state", "properties"],
  update_entity_state: ["kind", "entity_ref", "state"],
  create_relationship: RELATIONSHIP_EFFECT_FIELDS,
  update_relationship: RELATIONSHIP_EFFECT_FIELDS,
  delete_relationship: RELATIONSHIP_EFFECT_FIELDS.filter((field) => field !== "properties"),
};

/**
 * Whether these fields can show the whole step. A step of another kind, or
 * one with a setting these fields lack (a starting state on a new record,
 * records left out of a list), is kept whole: reading it into the fields and
 * back would silently drop that setting.
 */
function isFullyEditableEffect(kind: string, effect: Record<string, unknown>): boolean {
  const fields = EDITABLE_EFFECT_FIELDS[kind];
  return fields !== undefined && Object.keys(effect).every((key) => fields.includes(key));
}

function effectFormFromSchema(
  effect: Record<string, unknown>,
  index: number,
): OperationEffectForm {
  const kind = stringValue(effect.kind);
  const preserved = kind && !isFullyEditableEffect(kind, effect) ? effect : undefined;
  const propertyAssignments = preserved
    ? []
    : assignmentFormsFromProperties(effect.properties);
  return {
    ...(preserved ? { preserved } : {}),
    id: crypto.randomUUID?.() ?? `effect-${index}`,
    kind: stringValue(effect.kind) || "update_target_properties",
    ref: stringValue(effect.ref),
    entityType: stringValue(effect.entity_type),
    canonicalName: formatEffectValue(effect.canonical_name),
    entityRef: stringValue(effect.entity_ref) || "target",
    state: formatStateValue(effect.state),
    relationshipType: stringValue(effect.relationship_type),
    relationshipRef: stringValue(effect.relationship_ref),
    fromRef: stringValue(effect.from_ref) || "target",
    toRef: stringValue(effect.to_ref) || "target",
    propertyAssignments,
    propertiesText: formatEffectProperties(effect.properties),
  };
}

function effectFromForm(effect: OperationEffectForm): Record<string, unknown> | null {
  if (effect.preserved) return effect.preserved;
  const kind = effect.kind.trim();
  if (!kind) return null;
  const payload: Record<string, unknown> = { kind };
  const properties = propertiesFromAssignments(effect);

  if (kind === "create_entity") {
    payload.ref = effect.ref.trim() || undefined;
    payload.entity_type = effect.entityType.trim();
    payload.canonical_name = parseEffectValue(effect.canonicalName.trim());
    if (Object.keys(properties).length) payload.properties = properties;
  } else if (kind === "update_target_properties") {
    payload.properties = properties;
  } else if (kind === "update_entity" || kind === "update_entity_state") {
    payload.entity_ref = effect.entityRef.trim() || "target";
    if (effect.state.trim()) payload.state = parseStateValue(effect.state.trim());
    if (kind === "update_entity" && Object.keys(properties).length) {
      payload.properties = properties;
    }
  } else if (
    kind === "create_relationship" ||
    kind === "update_relationship" ||
    kind === "delete_relationship"
  ) {
    if (effect.relationshipRef.trim()) {
      payload.relationship_ref = effect.relationshipRef.trim();
    }
    payload.relationship_type = effect.relationshipType.trim();
    payload.from_ref = effect.fromRef.trim() || "target";
    payload.to_ref = effect.toRef.trim() || "target";
    if (kind !== "delete_relationship" && Object.keys(properties).length) {
      payload.properties = properties;
    }
  }

  return Object.fromEntries(
    Object.entries(payload).filter(([, value]) => value !== undefined),
  );
}

function parameterSchemaFromInputs(form: OperationFormState): Record<string, unknown> {
  const base = isRecord(form.parameterSchema) ? form.parameterSchema : {};
  const baseProperties = isRecord(base.properties) ? base.properties : {};
  const properties: Record<string, unknown> = {};
  const required: string[] = [];

  for (const input of form.inputs) {
    const name = input.name.trim();
    if (!name) continue;
    const existingProperty = isRecord(baseProperties[name]) ? baseProperties[name] : {};
    properties[name] = {
      ...existingProperty,
      type: input.type || "string",
      title: input.label.trim() || titleize(name),
      ...(input.description.trim() ? { description: input.description.trim() } : {}),
    };
    if (input.required) required.push(name);
  }

  return {
    ...base,
    type: "object",
    properties,
    required,
  };
}

function inputFormsFromSchema(schema: unknown): OperationParameterForm[] {
  if (!isRecord(schema) || !isRecord(schema.properties)) return [];
  const required = new Set(
    Array.isArray(schema.required)
      ? schema.required.filter((item): item is string => typeof item === "string")
      : [],
  );

  return Object.entries(schema.properties).map(([name, raw], index) => {
    const property = isRecord(raw) ? raw : {};
    const label = stringValue(property.title) || titleize(name);
    return {
      id: crypto.randomUUID?.() ?? `input-${index}`,
      name,
      label,
      type: stringValue(property.type) || "string",
      required: required.has(name),
      description: stringValue(property.description),
    };
  });
}

function propertiesFromAssignments(
  effect: OperationEffectForm,
): Record<string, unknown> {
  const assignments = effect.propertyAssignments
    .map(assignmentFromForm)
    .filter((assignment): assignment is [string, unknown] => assignment !== null);
  if (assignments.length) {
    return Object.fromEntries(assignments);
  }
  return parseEffectProperties(effect.propertiesText);
}

function assignmentFromForm(
  assignment: OperationPropertyAssignment,
): [string, unknown] | null {
  const property = assignment.property.trim();
  if (!property) return null;
  return [property, valueFromAssignment(assignment)];
}

// The run facts a property may record with {"run": "<field>"}. Mirrors the
// server's fixed allowlist (RUN_BINDING_FIELDS in effects_refs.py), which
// rejects any other field when the operation type is saved.
export const RUN_BINDING_FIELDS = [
  "id",
  "proposed_by",
  "proposed_at",
  "approved_by",
  "approved_at",
  "executed_by",
  "executed_at",
  "proposed_by_name",
  "approved_by_name",
  "executed_by_name",
] as const;

/** How the operation editor names each run fact. */
export const RUN_BINDING_FIELD_LABELS: Record<
  (typeof RUN_BINDING_FIELDS)[number],
  LocalizedText
> = {
  approved_by: defineText("Approved by"),
  approved_at: defineText("Approved at"),
  executed_by: defineText("Run by"),
  executed_at: defineText("Run at"),
  proposed_by: defineText("Proposed by"),
  proposed_at: defineText("Proposed at"),
  proposed_by_name: defineText("Proposed by (name)"),
  approved_by_name: defineText("Approved by (name)"),
  executed_by_name: defineText("Run by (name)"),
  id: defineText("Action run ID"),
};

export function isRunBindingField(value: unknown): value is string {
  return (
    typeof value === "string" &&
    (RUN_BINDING_FIELDS as readonly string[]).includes(value)
  );
}

function valueFromAssignment(assignment: OperationPropertyAssignment): unknown {
  const source = assignment.source.trim();
  switch (assignment.sourceKind) {
    case "input":
      return source ? { parameter: source } : { value: "" };
    case "target":
      return source ? { target_property: source } : { value: "" };
    case "now":
      return { now: true };
    case "target_id":
      return { target_entity_id: true };
    case "operation_run_id":
      return { operation_run_id: true };
    case "run":
      return isRunBindingField(source) ? { run: source } : { value: "" };
    case "literal":
    default:
      return parseEffectValue(source);
  }
}

function assignmentFormsFromProperties(value: unknown): OperationPropertyAssignment[] {
  if (!isRecord(value)) return [];
  return Object.entries(value).map(([property, rawValue], index) => ({
    id: crypto.randomUUID?.() ?? `assignment-${index}`,
    property,
    ...assignmentSourceFromValue(rawValue),
  }));
}

function assignmentSourceFromValue(value: unknown): {
  sourceKind: string;
  source: string;
} {
  if (isRecord(value)) {
    if (typeof value.parameter === "string") {
      return { sourceKind: "input", source: value.parameter };
    }
    if (typeof value.target_property === "string") {
      return { sourceKind: "target", source: value.target_property };
    }
    if (value.now === true) return { sourceKind: "now", source: "" };
    if (value.target_entity_id === true) return { sourceKind: "target_id", source: "" };
    if (value.operation_run_id === true) {
      return { sourceKind: "operation_run_id", source: "" };
    }
    if (isRunBindingField(value.run)) return { sourceKind: "run", source: value.run };
  }
  return { sourceKind: "literal", source: formatEffectValue(value) };
}

function parseEffectProperties(value: string): Record<string, unknown> {
  const properties: Record<string, unknown> = {};
  for (const rawLine of value.split("\n")) {
    const line = rawLine.trim();
    if (!line || line.startsWith("#")) continue;
    const separator = line.indexOf("=");
    if (separator <= 0) continue;
    const key = line.slice(0, separator).trim();
    const rawValue = line.slice(separator + 1).trim();
    if (key) properties[key] = parseEffectValue(rawValue);
  }
  return properties;
}

function parseEffectValue(value: string): unknown {
  if (value.startsWith("json:")) {
    try {
      return { value: JSON.parse(value.slice("json:".length)) };
    } catch {
      return { value: value.slice("json:".length) };
    }
  }
  if (value.startsWith("$") && value.length > 1) {
    return { parameter: value.slice(1) };
  }
  if (value.startsWith("target.") && value.length > "target.".length) {
    return { target_property: value.slice("target.".length) };
  }
  if (value === "target_entity_id()") return { target_entity_id: true };
  if (value === "operation_run_id()") return { operation_run_id: true };
  if (value === "now()") return { now: true };
  if (value.startsWith("run.") && isRunBindingField(value.slice("run.".length))) {
    return { run: value.slice("run.".length) };
  }
  return { value };
}

// A state is a literal name, or a run value the server resolves: "$name" binds
// an operation parameter (including a function's declared output) and
// "target.name" binds a target property. State names are snake_case, so the
// prefixes cannot collide with a literal.
function parseStateValue(value: string): unknown {
  if (value.startsWith("$") || value.startsWith("target.")) return parseEffectValue(value);
  return value;
}

function formatStateValue(value: unknown): string {
  return isRecord(value) ? formatEffectValue(value) : stringValue(value);
}

function formatEffectProperties(value: unknown): string {
  if (!isRecord(value)) return "";
  return Object.entries(value)
    .map(([key, rawValue]) => `${key}=${formatEffectValue(rawValue)}`)
    .join("\n");
}

function formatEffectValue(value: unknown): string {
  if (isRecord(value)) {
    if (typeof value.parameter === "string") return `$${value.parameter}`;
    if (typeof value.target_property === "string") return `target.${value.target_property}`;
    if (value.target_entity_id === true) return "target_entity_id()";
    if (value.operation_run_id === true) return "operation_run_id()";
    if (value.now === true) return "now()";
    if (isRunBindingField(value.run)) return `run.${value.run}`;
    if ("value" in value) {
      return formatLiteralEffectValue(value.value);
    }
  }
  return formatLiteralEffectValue(value);
}

function formatLiteralEffectValue(value: unknown): string {
  if (typeof value === "string") return value;
  if (value === undefined) return "";
  return `json:${JSON.stringify(value)}`;
}

function titleize(value: string): string {
  return value
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}

function stringValue(value: unknown): string {
  return typeof value === "string" ? value : "";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
