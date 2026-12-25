import { humanize } from "@/modules/operations/operationsRuntimeFormat";

export interface SchemaField {
  name: string;
  label: string;
  type: "string" | "number" | "boolean";
  required: boolean;
  defaultValue: string;
}

export function schemaFields(schema: Record<string, unknown>): SchemaField[] {
  const properties = schema.properties;
  if (!properties || typeof properties !== "object" || Array.isArray(properties)) return [];
  const required = new Set(Array.isArray(schema.required) ? schema.required.filter((value): value is string => typeof value === "string") : []);
  return Object.entries(properties as Record<string, unknown>).flatMap(([name, raw]) => {
    if (!raw || typeof raw !== "object" || Array.isArray(raw)) return [];
    const property = raw as Record<string, unknown>;
    const rawType = property.type;
    const type: SchemaField["type"] = rawType === "number" || rawType === "integer" ? "number" : rawType === "boolean" ? "boolean" : "string";
    const defaultValue = property.default == null
      ? type === "boolean" ? "false" : ""
      : String(property.default);
    return [{ name, label: typeof property.title === "string" ? property.title : humanize(name), type, required: required.has(name), defaultValue }];
  });
}

function typedValue(value: string, field: SchemaField): unknown {
  if (field.type === "boolean") return value === "true";
  if (field.type === "number") return Number(value);
  return value;
}

export function proposalParameters(
  fields: SchemaField[],
  values: Record<string, string>,
): Record<string, unknown> {
  return Object.fromEntries(
    fields.flatMap((field) => {
      const value = values[field.name] ?? field.defaultValue;
      if (!field.required && value.trim() === "") return [];
      return [[field.name, typedValue(value, field)]];
    }),
  );
}

export function missingRequired(fields: SchemaField[], values: Record<string, string>): boolean {
  return fields.some((field) => field.required && !(values[field.name] ?? field.defaultValue).trim());
}
