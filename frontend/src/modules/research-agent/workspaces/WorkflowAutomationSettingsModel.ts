import type { ManagedPipelineNodeRead } from "@/modules/pipelines/api";

export type SettingsField = {
  name: string;
  type: string;
  title: string | null;
  description: string | null;
  enumValues: string[];
  required: boolean;
  defaultValue: unknown;
  children: SettingsField[];
  presentation: Record<string, unknown>;
};

export type SettingsValidationResult = string | null;

export function settingsFields(schema: Record<string, unknown>): SettingsField[] {
  const properties = schema.properties;
  if (!properties || typeof properties !== "object" || Array.isArray(properties)) {
    return [];
  }
  const required = Array.isArray(schema.required)
    ? new Set(schema.required.filter((item): item is string => typeof item === "string"))
    : new Set<string>();
  return Object.entries(properties as Record<string, unknown>).map(([name, raw]) => {
    const field = raw && typeof raw === "object" ? (raw as Record<string, unknown>) : {};
    const enumValues = Array.isArray(field.enum)
      ? field.enum.filter((item): item is string => typeof item === "string")
      : [];
    return {
      name,
      type: typeof field.type === "string" ? field.type : "string",
      title: typeof field.title === "string" ? field.title : null,
      description: typeof field.description === "string" ? field.description : null,
      enumValues,
      required: required.has(name),
      defaultValue: field.default,
      children: settingsFields(field),
      presentation:
        field["x-lodge-ui"] &&
        typeof field["x-lodge-ui"] === "object" &&
        !Array.isArray(field["x-lodge-ui"])
          ? (field["x-lodge-ui"] as Record<string, unknown>)
          : {},
    };
  });
}

export function nodeConfigSettingsWithDefaults(
  config: Record<string, unknown>,
  fields: SettingsField[],
  storageKey: string | null,
): Record<string, unknown> {
  const source =
    storageKey && isRecord(config[storageKey])
      ? (config[storageKey] as Record<string, unknown>)
      : config;
  const settings = { ...source };
  for (const field of fields) {
    if (settings[field.name] === undefined && field.defaultValue !== undefined) {
      settings[field.name] = field.defaultValue;
    }
  }
  return settings;
}

export function configWithDraftSettings(
  currentConfig: Record<string, unknown>,
  fields: SettingsField[],
  draft: Record<string, unknown>,
  storageKey: string | null,
): Record<string, unknown> {
  const next = { ...currentConfig };
  const pruned = pruneFields(fields, draft);
  if (storageKey) {
    if (Object.keys(pruned).length > 0) {
      next[storageKey] = pruned;
    } else {
      delete next[storageKey];
    }
    return next;
  }
  for (const field of fields) {
    delete next[field.name];
  }
  return { ...next, ...pruned };
}

export function settingsWithDefaults(
  node: Pick<ManagedPipelineNodeRead, "config">,
  fields: SettingsField[],
): Record<string, unknown> {
  const settings = settingsFromNode(node);
  for (const field of fields) {
    if (settings[field.name] === undefined && field.defaultValue !== undefined) {
      settings[field.name] = field.defaultValue;
    }
  }
  return settings;
}

export function settingsFromNode(
  node: Pick<ManagedPipelineNodeRead, "config">,
): Record<string, unknown> {
  const settings = node.config.settings;
  return settings && typeof settings === "object" && !Array.isArray(settings)
    ? { ...(settings as Record<string, unknown>) }
    : {};
}

export function validateRequiredSettings(
  fields: SettingsField[],
  settings: Record<string, unknown>,
): string | null {
  const missing = missingRequiredSettings(fields, settings);
  return missing.length > 0 ? `Required settings missing: ${missing.join(", ")}` : null;
}

function missingRequiredSettings(
  fields: SettingsField[],
  settings: Record<string, unknown>,
): string[] {
  const missing: string[] = [];
  for (const field of fields) {
    const value = settings[field.name];
    if (field.required && isUnset(value)) {
      missing.push(field.title || field.name);
      continue;
    }
    if (field.type === "object" && field.children.length > 0 && isRecord(value)) {
      missing.push(...missingRequiredSettings(field.children, value));
    }
  }
  return missing;
}

export function validateSettingTypes(
  fields: SettingsField[],
  settings: Record<string, unknown>,
): SettingsValidationResult {
  for (const field of fields) {
    const error = validateSettingFieldType(field, settings[field.name]);
    if (error) return error;
  }
  return null;
}

function validateSettingFieldType(
  field: SettingsField,
  value: unknown,
): SettingsValidationResult {
  if (isUnset(value)) return null;
  const label = field.title || field.name;
  if (field.type === "object") {
    if (!isRecord(value)) return `${label} must be an object`;
    for (const child of field.children) {
      const error = validateSettingFieldType(child, value[child.name]);
      if (error) return error;
    }
    return null;
  }
  if (field.type === "array") {
    return Array.isArray(value) ? null : `${label} must be a list`;
  }
  if (field.type === "integer") {
    return typeof value === "number" && Number.isInteger(value)
      ? null
      : `${label} must be an integer`;
  }
  if (field.type === "number") {
    return typeof value === "number" && Number.isFinite(value)
      ? null
      : `${label} must be a number`;
  }
  if (field.type === "boolean") {
    return typeof value === "boolean" ? null : `${label} must be true or false`;
  }
  if (field.type === "string") {
    return typeof value === "string" ? null : `${label} must be text`;
  }
  return null;
}

export function pruneUnsetSettings(settings: Record<string, unknown>): Record<string, unknown> {
  return Object.fromEntries(
    Object.entries(settings).filter(([, value]) => !isUnset(value)),
  );
}

function pruneFields(
  fields: SettingsField[],
  settings: Record<string, unknown>,
): Record<string, unknown> {
  const allowed = new Set(fields.map((field) => field.name));
  return Object.fromEntries(
    Object.entries(settings).filter(
      ([key, value]) => allowed.has(key) && !isUnset(value),
    ),
  );
}

export function coerceSettingValue(value: string, field: Pick<SettingsField, "type">): unknown {
  if (value === "") return "";
  if (field.type === "integer") {
    const parsed = Number.parseInt(value, 10);
    return Number.isFinite(parsed) ? parsed : value;
  }
  if (field.type === "number") {
    const parsed = Number(value);
    return Number.isFinite(parsed) ? parsed : value;
  }
  return value;
}

export function coerceStructuredSettingValue(
  value: string,
  field: Pick<SettingsField, "type">,
): unknown {
  if (value.trim() === "") return "";
  if (field.type === "array") {
    return value
      .split(/\n|,/)
      .map((item) => item.trim())
      .filter(Boolean);
  }
  if (field.type === "object") {
    return Object.fromEntries(
      value
        .split("\n")
        .map((line) => line.trim())
        .filter(Boolean)
        .map((line) => {
          const [key, ...rest] = line.split("=");
          return [key.trim(), rest.join("=").trim()];
        })
        .filter(([key]) => key),
    );
  }
  return value;
}

function isUnset(value: unknown): boolean {
  return value === undefined || value === null || value === "";
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
