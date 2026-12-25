/** Column and naming rules shared by the tabular mapping draft and editor. */

export function slugifyEntityType(value: string): string {
  const slug = value
    .trim()
    .toLowerCase()
    .replace(/[^a-z0-9_]+/g, "_")
    .replace(/^_+|_+$/g, "")
    .replace(/_{2,}/g, "_");
  if (!slug) return "entity";
  return /^[a-z_]/.test(slug) ? slug : `entity_${slug}`;
}

export function humanizeName(value: string): string {
  return value
    .trim()
    .replace(/[_-]+/g, " ")
    .replace(/\s+/g, " ")
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function templateTokens(value: string): string[] {
  return Array.from(value.matchAll(/\{([a-zA-Z_][a-zA-Z0-9_]*)\}/g)).map(
    (match) => match[1],
  );
}

export const INTERNAL_ROW_ID_COLUMN = "__row_id";

export function usesRowIdentity(identityColumns: string[]): boolean {
  return (
    identityColumns.length === 1 &&
    identityColumns[0] === INTERNAL_ROW_ID_COLUMN
  );
}

export function isLodgeMetadataColumn(column: string): boolean {
  const normalized = stripGeneratedColumnSuffix(column);
  return (
    normalized === "row_id" ||
    normalized.startsWith("_lodge_") ||
    normalized.startsWith("__lodge_") ||
    LODGE_METADATA_COLUMNS.has(normalized) ||
    LODGE_METADATA_PREFIXES.some((prefix) => normalized.startsWith(prefix))
  );
}

export function isOntologySourceColumn(column: string): boolean {
  return column.length > 0 && !isLodgeMetadataColumn(column);
}

export function isOntologyPropertyName(value: string): boolean {
  return /^[a-z][a-z0-9_]{0,63}$/.test(value.trim());
}

const LODGE_METADATA_COLUMNS = new Set([
  "agent_error",
  "agent_model",
  "agent_prompt_hash",
  "agent_response_json",
  "agent_status",
  "lodge_managed_cell_fingerprints",
  "lodge_provider_evidence_refs",
]);

const LODGE_METADATA_PREFIXES = ["lodge_document_"];

function stripGeneratedColumnSuffix(column: string): string {
  let normalized = column.trim();
  while (/_(?:x|y|\d+)$/.test(normalized)) {
    normalized = normalized.replace(/_(?:x|y|\d+)$/, "");
  }
  return normalized;
}
