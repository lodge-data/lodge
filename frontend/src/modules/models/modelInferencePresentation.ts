import type { ModelAsset } from "./api";

export class ModelInputCoercionError extends Error {
  readonly rowNumber: number;
  readonly columnName: string;

  constructor(rowNumber: number, columnName: string) {
    super();
    this.rowNumber = rowNumber;
    this.columnName = columnName;
  }
}

export function displayModelValue(value: unknown): string {
  if (value === null || value === undefined) return "—";
  if (Array.isArray(value)) return value.map(displayModelValue).join(", ");
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([key, nested]) => `${key}: ${displayModelValue(nested)}`)
      .join(" · ");
  }
  return String(value);
}

export function displayExtractionValue(value: unknown): string {
  if (typeof value !== "string") return displayModelValue(value);
  try {
    return displayModelValue(JSON.parse(value));
  } catch {
    return value;
  }
}

export function emptyModelInputRow(model: ModelAsset): Record<string, string> {
  return Object.fromEntries(
    modelInputColumns(model).map((column) => [
      column.name,
      (column.dtype ?? column.type ?? "").toLowerCase().includes("bool")
        ? "false"
        : "",
    ]),
  );
}

export function coerceModelRows(
  model: ModelAsset,
  rows: Array<Record<string, string>>,
): Array<Record<string, unknown>> {
  const columns = modelInputColumns(model);
  return rows.map((row, rowIndex) =>
    Object.fromEntries(
      columns.map((column) => {
        const raw = row[column.name] ?? "";
        const type = (column.dtype ?? column.type ?? "string").toLowerCase();
        if (type.includes("bool")) return [column.name, raw === "true"];
        if (
          ["int", "float", "double", "number"].some((name) =>
            type.includes(name),
          )
        ) {
          const value = Number(raw);
          if (raw.trim() === "" || !Number.isFinite(value)) {
            throw new ModelInputCoercionError(rowIndex + 1, column.name);
          }
          return [column.name, value];
        }
        return [column.name, raw];
      }),
    ),
  );
}

export function modelInputColumns(model: ModelAsset) {
  const schema = model.input_schema;
  if (schema.columns?.length) return schema.columns;
  if (schema.type !== "array") return [];
  if (schema.items?.type === "string") return [{ name: "text", type: "string" }];
  if (schema.items?.type !== "object") return [];
  const properties = schema.items.properties ?? {};
  return Array.from(new Set([
    ...(schema.items.required ?? []),
    ...Object.keys(properties).filter((name) =>
      ["string", "number", "integer", "boolean"].includes(properties[name].type ?? ""),
    ),
  ])).map((name) => ({ name, type: properties[name]?.type ?? "string" }));
}
