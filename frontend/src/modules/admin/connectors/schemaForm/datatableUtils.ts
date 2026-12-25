export function isColumnNameField(
  fieldName: string,
  schema: { type: string },
): boolean {
  if (schema.type !== "string") return false;
  if (fieldName === "seed_column") return true;
  const normalized = fieldName.toLowerCase();
  return normalized.endsWith("_column") || normalized.endsWith("_column_name");
}
