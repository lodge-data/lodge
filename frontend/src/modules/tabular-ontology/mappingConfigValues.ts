/** Readers for untyped stored ``mapping_config`` values. */

/**
 * Keys a draft row did not model, kept verbatim so a save writes them back.
 * The editor owns only the fields it shows. Dropping the rest on save would
 * silently delete them from the stored mapping.
 */
export type PreservedFields = Record<string, unknown>;

export function unmodeledFields(
  record: Record<string, unknown>,
  modeled: Set<string>,
): PreservedFields {
  return Object.fromEntries(
    Object.entries(record).filter(([key]) => !modeled.has(key)),
  );
}

export function stringValue(value: unknown): string | null {
  return typeof value === "string" && value.trim() ? value : null;
}

export function stringArray(value: unknown): string[] {
  return Array.isArray(value)
    ? value.filter((item): item is string => typeof item === "string")
    : [];
}

export function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}
