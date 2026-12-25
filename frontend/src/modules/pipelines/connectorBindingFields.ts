import type {
  ConnectorSchema,
  ConnectorFieldSchema,
  ConnectorTypeSpec,
} from "@/api/types";

export interface ConnectorDatatableBindingField {
  key: string;
  label: string;
  description: string | null;
  required: boolean;
  recommended: boolean;
}

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function titleFor(key: string, field: ConnectorFieldSchema): string {
  return text(field.title) || key;
}

function isDatatableIdField(key: string, field: ConnectorFieldSchema): boolean {
  if (field.type !== "string") return false;
  if (key === "seed_datatable_id") return true;
  const haystack = [
    key,
    field.title ?? "",
    field.description ?? "",
    field.format ?? "",
  ]
    .join(" ")
    .toLowerCase();
  return (
    haystack.includes("datatable") &&
    (haystack.includes(" id") ||
      haystack.includes("_id") ||
      haystack.includes("uuid") ||
      field.format === "uuid")
  );
}

export function connectorDatatableBindingFields(
  spec: ConnectorTypeSpec | null | undefined,
): ConnectorDatatableBindingField[] {
  return connectorDatatableBindingFieldsFromSchema(spec?.config_schema);
}

export function connectorDatatableBindingFieldsFromSchema(
  schema: ConnectorSchema | null | undefined,
): ConnectorDatatableBindingField[] {
  const properties = schema?.properties ?? {};
  const required = new Set(schema?.required ?? []);
  return Object.entries(properties)
    .filter(([key, field]) => isDatatableIdField(key, field))
    .map(([key, field]) => ({
      key,
      label: titleFor(key, field),
      description: text(field.description) || null,
      required: required.has(key),
      recommended: key === "seed_datatable_id",
    }))
    .sort((left, right) => {
      if (left.recommended !== right.recommended) return left.recommended ? -1 : 1;
      if (left.required !== right.required) return left.required ? -1 : 1;
      return left.label.localeCompare(right.label);
    });
}

export function defaultConnectorBindingField(
  fields: ConnectorDatatableBindingField[],
  usedFields: ReadonlySet<string>,
): string {
  const preferred = fields.find((field) => field.recommended);
  if (preferred && !usedFields.has(preferred.key)) return preferred.key;
  return fields.find((field) => !usedFields.has(field.key))?.key ?? "";
}

export function reconcileConnectorBindingSelections(
  upstreamNodeKeys: string[],
  current: Record<string, string>,
  fields: ConnectorDatatableBindingField[],
): Record<string, string> {
  const available = new Set(fields.map((field) => field.key));
  const used = new Set<string>();
  const next: Record<string, string> = {};

  for (const nodeKey of upstreamNodeKeys) {
    const saved = current[nodeKey];
    if (saved && available.has(saved) && !used.has(saved)) {
      next[nodeKey] = saved;
      used.add(saved);
      continue;
    }

    const fallback = defaultConnectorBindingField(fields, used);
    next[nodeKey] = fallback;
    if (fallback) used.add(fallback);
  }

  return next;
}
