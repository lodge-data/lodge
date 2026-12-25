import type { ConnectorFieldSchema } from "@/api/types";

export function titleFor(name: string, schema?: Pick<ConnectorFieldSchema, "title">): string {
  if (schema?.title) return schema.title;
  const spaced = name.replace(/_/g, " ");
  return spaced.charAt(0).toUpperCase() + spaced.slice(1);
}

export function isRenderableField(field: ConnectorFieldSchema): boolean {
  if (
    !["string", "number", "integer", "boolean", "object", "array"].includes(
      field.type,
    )
  ) {
    return false;
  }
  if (field.type === "array") {
    if (!field.items || field.items.type !== "string") return false;
  }
  if (field.type === "string" && field.format) {
    if (
      !["email", "date", "uri", "password", "textarea", "uuid"].includes(
        field.format,
      )
    ) {
      return false;
    }
  }
  return true;
}

export function isEmptyFormValue(value: unknown): boolean {
  if (value === undefined || value === null || value === "") return true;
  if (Array.isArray(value)) return value.length === 0;
  if (typeof value === "object") return Object.keys(value).length === 0;
  return false;
}

export function isWideField(field: ConnectorFieldSchema): boolean {
  if (field.type === "array" || field.type === "object") return true;
  if (field.type === "string" && field.format === "textarea") return true;
  if (field.type === "string" && field.format === "uri") return true;
  return false;
}
