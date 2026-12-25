import type { ConnectorFieldSchema } from "@/api/types";

export function isDataTableIdReferenceField(
  fieldName: string,
  schema: ConnectorFieldSchema,
): boolean {
  if (schema.type !== "string") return false;
  if (fieldName === "seed_datatable_id") return true;
  if (schema.format === "uuid" && /(^|_)data_?table(_|$)/i.test(fieldName)) {
    return true;
  }
  return /(^|_)data_?table_id$/i.test(fieldName);
}
