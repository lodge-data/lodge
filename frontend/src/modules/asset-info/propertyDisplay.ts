const TECHNICAL_PROPERTY_NAMES = new Set([
  "asset_id",
  "datatable_id",
  "id",
  "identity",
  "mapping_id",
  // Bookkeeping: which properties hold the latest value of a dated series.
  "native_shadows",
  "project_id",
  "provenance",
  "provenance_datatable_id",
  "row_id",
  "row_key",
  "source_mapping_id",
  "source_transaction_id",
  "tabular",
  "tenant_id",
  "transaction_id",
  "why",
]);

const TECHNICAL_SUFFIXES = ["_id", "_ids", "_uuid", "_hash", "_key"];

function normalizedKey(key: string): string {
  return key.trim().replace(/^_+/, "").toLowerCase();
}

/** A name Lodge writes for its own bookkeeping (a listed name, or one that
 *  starts with an underscore): never a property a person declared or
 *  asserted, so no record view shows it. */
export function isBookkeepingPropertyKey(key: string): boolean {
  const normalized = normalizedKey(key);
  return (
    !normalized ||
    key.trim().startsWith("_") ||
    TECHNICAL_PROPERTY_NAMES.has(normalized)
  );
}

/** Bookkeeping, or a name that reads like an internal reference
 *  (``*_id``, ``*_hash``). A record profile still shows a name of the second
 *  kind when its type declares it or a source asserted it. */
export function isTechnicalPropertyKey(key: string): boolean {
  if (isBookkeepingPropertyKey(key)) return true;
  const normalized = normalizedKey(key);
  return TECHNICAL_SUFFIXES.some((suffix) => normalized.endsWith(suffix));
}

/** A record's property bag for its profile: bookkeeping names dropped and
 *  each value cleaned of technical keys. Whether a remaining name that reads
 *  as technical shows is the profile's call, from the type and the claims. */
export function profilePropertiesForDisplay(
  properties: Record<string, unknown>,
): Record<string, unknown> {
  const cleaned = sanitizePropertiesForDisplay(properties, isBookkeepingPropertyKey);
  return (cleaned ?? {}) as Record<string, unknown>;
}

/** ``value`` with technical keys dropped at every depth. ``isDroppedKey``
 *  decides the top level only; nested keys always use the technical test. */
export function sanitizePropertiesForDisplay(
  value: unknown,
  isDroppedKey: (key: string) => boolean = isTechnicalPropertyKey,
): unknown {
  if (value === null || value === undefined) return value;
  if (typeof value !== "object") return value;

  if (Array.isArray(value)) {
    const cleaned = value
      .map((item) => sanitizePropertiesForDisplay(item))
      .filter((item) => !isEmptyDisplayValue(item));
    return cleaned.length > 0 ? cleaned : undefined;
  }

  const cleanedEntries = Object.entries(value as Record<string, unknown>)
    .filter(([key]) => !isDroppedKey(key))
    .map(([key, item]) => [key, sanitizePropertiesForDisplay(item)] as const)
    .filter(([, item]) => !isEmptyDisplayValue(item));

  if (cleanedEntries.length === 0) return undefined;
  return Object.fromEntries(cleanedEntries);
}

function isEmptyDisplayValue(value: unknown): boolean {
  if (value === undefined) return true;
  if (Array.isArray(value)) return value.length === 0;
  return (
    value !== null &&
    typeof value === "object" &&
    Object.keys(value as Record<string, unknown>).length === 0
  );
}
