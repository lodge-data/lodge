export type BindingSource =
  | "literal"
  | "property"
  | "event"
  | "record"
  | "linked";

export interface ActionInputDefinition {
  name: string;
  label: string;
  description: string;
  type: string;
  required: boolean;
}

export function actionInputDefinitions(
  parameterSchema: Record<string, unknown> | undefined,
): ActionInputDefinition[] {
  const properties = recordValue(parameterSchema?.properties);
  const required = new Set(
    Array.isArray(parameterSchema?.required)
      ? parameterSchema.required.filter(
          (value): value is string => typeof value === "string",
        )
      : [],
  );
  return Object.entries(properties).map(([name, raw]) => {
    const definition = recordValue(raw);
    return {
      name,
      label: stringValue(definition.title) || humanize(name),
      description: stringValue(definition.description),
      type: stringValue(definition.type) || "string",
      required: required.has(name),
    };
  });
}

export function requiredBindingsComplete(
  inputs: ActionInputDefinition[],
  bindings: Record<string, unknown>,
): boolean {
  return inputs
    .filter((input) => input.required)
    .every((input) => bindingValue(bindings[input.name]).trim());
}

export function bindingSummary(value: unknown): string {
  const binding = recordValue(value);
  const source = bindingSource(binding);
  const boundValue = bindingValue(value);
  if (!boundValue) return "Not supplied";
  if (source === "linked") return `Linked object: ${boundValue}`;
  if (source === "record") return `This object's ${recordFieldLabel(boundValue)}`;
  if (source === "property") return `Object property: ${boundValue}`;
  if (source === "event") return `Event field: ${boundValue}`;
  return `Fixed value: ${boundValue}`;
}

export function bindingSource(binding: Record<string, unknown>): BindingSource {
  if ("property" in binding) return "property";
  if ("event" in binding) return "event";
  if ("record" in binding) return "record";
  if ("linked" in binding) return "linked";
  return "literal";
}

export function recordValue(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

export function stringValue(value: unknown): string {
  return typeof value === "string" ? value : "";
}

export function bindingValue(value: unknown): string {
  const binding = recordValue(value);
  const source = bindingSource(binding);
  if (source !== "linked") return stringValue(binding[source]);
  const link = recordValue(binding.linked);
  const relationship = stringValue(link.relationship);
  const read =
    stringValue(link.property) || recordFieldLabel(stringValue(link.record));
  return relationship && read ? `${read} through ${relationship}` : "";
}

function recordFieldLabel(field: string): string {
  return field === "id" ? "ID" : field;
}

function humanize(value: string): string {
  return value
    .split("_")
    .filter(Boolean)
    .map((part) => part.charAt(0).toUpperCase() + part.slice(1))
    .join(" ");
}
