import type { ConnectorWriteField } from "@/api/connectorWriteTypes";

/** A record template value as stored: one text, a list, name/value pairs, or JSON. */
type TemplateValue = string | string[] | Record<string, string> | object;

/** Fields that apply to `operation`, in the writer's declared order. */
export function applicableFields(
  fields: ConnectorWriteField[],
  operation: string,
): ConnectorWriteField[] {
  return fields.filter(
    (field) => field.operations.length === 0 || field.operations.includes(operation),
  );
}

/** The template keeping only fields that apply to `operation`. */
export function templateForOperation(
  template: Record<string, unknown> | undefined,
  fields: ConnectorWriteField[],
  operation: string,
): Record<string, unknown> | undefined {
  if (!template) return undefined;
  const names = new Set(applicableFields(fields, operation).map((field) => field.name));
  const kept = Object.fromEntries(Object.entries(template).filter(([name]) => names.has(name)));
  return Object.keys(kept).length ? kept : undefined;
}

/** Editor text for a stored value. */
export function fieldText(kind: ConnectorWriteField["kind"], value: unknown): string {
  if (kind === "list") {
    return Array.isArray(value) ? value.filter((item) => typeof item === "string").join("\n") : "";
  }
  if (kind === "json") {
    return value === undefined || typeof value === "string" ? (value ?? "") : JSON.stringify(value, null, 2);
  }
  if (kind === "mapping") {
    return value && typeof value === "object" && !Array.isArray(value)
      ? Object.entries(value as Record<string, unknown>)
          .map(([name, item]) => `${name} = ${typeof item === "string" ? item : String(item ?? "")}`)
          .join("\n")
      : "";
  }
  return typeof value === "string" ? value : "";
}

/** The stored value for editor text; `undefined` when the field is empty.
 *  A mapping line without " = " keeps its text as the name with an empty value,
 *  so nothing typed is dropped. */
export function fieldValue(
  kind: ConnectorWriteField["kind"],
  text: string,
): TemplateValue | undefined {
  if (kind === "text") return text.trim() ? text : undefined;
  if (kind === "json") {
    if (!text.trim()) return undefined;
    // Unfinished JSON is kept as typed; saving the action refuses it by name.
    try {
      return JSON.parse(text) as object;
    } catch {
      return text;
    }
  }
  const lines = text
    .split("\n")
    .map((line) => line.trim())
    .filter(Boolean);
  if (!lines.length) return undefined;
  if (kind === "list") return lines;
  return Object.fromEntries(
    lines.map((line) => {
      const split = line.indexOf("=");
      return split < 0
        ? [line, ""]
        : [line.slice(0, split).trim(), line.slice(split + 1).trim()];
    }),
  );
}
