import type { TabularOntologyMapping } from "./api";
import {
  stringArray,
  stringValue,
  unmodeledFields,
  type PreservedFields,
} from "./mappingConfigValues";

export interface RelationshipMappingDraft {
  relationship_type: string;
  source_columns: string[];
  /**
   * How the source column is read: one key, or a JSON array of them.
   *
   * Carried through the draft explicitly rather than defaulted on parse. An
   * absent value here would round-trip a fanned mapping back as a scalar one
   * and silently delete every edge but the first, which is how the `geometry`
   * property type was once lost on an editor save.
   */
  source_value_format?: "scalar" | "json_array";
  target_identity_columns: string[];
  target_mapping_id?: string | null;
  target_datatable_id?: string | null;
  /**
   * The other project of the organization that owns the target mapping, its
   * table and its records. Null or absent targets this project.
   */
  target_project_id?: string | null;
  /** Narrows the target lookup to one entity type. */
  target_entity_type?: string | null;
  /**
   * Links to the one record of target_entity_type holding the source value as
   * an identifier claim in this namespace, instead of a target mapping's rows.
   * Any string, even blank while the namespace is not picked yet, marks the
   * row as matched by identifier.
   */
  target_identifier_namespace?: string | null;
  /**
   * The kind of the records the source column holds ids of; the row then
   * matches by the value each record claims in target_identifier_namespace.
   * Any string, even blank while the kind is not picked yet, marks the column
   * as holding record ids.
   */
  source_record_entity_type?: string | null;
  /** The other project those records belong to; null is this project. */
  source_record_project_id?: string | null;
  valid_time_mode?: "auto" | "undated";
  valid_from_column?: string | null;
  valid_to_column?: string | null;
  /** A fixed date the mapping declares for every edge, instead of a column. */
  valid_from_date?: string | null;
  valid_to_date?: string | null;
  /** Unmodeled keys: join_table_id, join_*_columns, unresolved_target_policy, confidence. */
  preserved?: PreservedFields;
}

const MODELED_RELATIONSHIP_KEYS = new Set([
  "relationship_type",
  "source_columns",
  "source_value_format",
  "target_identity_columns",
  "target_mapping_id",
  "target_datatable_id",
  "target_project_id",
  "target_entity_type",
  "target_identifier_namespace",
  "source_record_entity_type",
  "source_record_project_id",
  "valid_time_mode",
  "valid_from_column",
  "valid_to_column",
  "valid_from_date",
  "valid_to_date",
]);

export function relationshipMappingsFromConfig(
  value: unknown,
): RelationshipMappingDraft[] {
  if (!Array.isArray(value)) return [];
  const out: RelationshipMappingDraft[] = [];
  for (const entry of value) {
    if (!entry || typeof entry !== "object") continue;
    const record = entry as Record<string, unknown>;
    out.push({
      relationship_type: stringValue(record.relationship_type) ?? "",
      source_columns: stringArray(record.source_columns),
      source_value_format:
        record.source_value_format === "json_array" ? "json_array" : undefined,
      target_identity_columns: stringArray(record.target_identity_columns),
      target_mapping_id: stringValue(record.target_mapping_id),
      target_datatable_id: stringValue(record.target_datatable_id),
      target_project_id: stringValue(record.target_project_id),
      target_entity_type: stringValue(record.target_entity_type),
      target_identifier_namespace: stringValue(
        record.target_identifier_namespace,
      ),
      source_record_entity_type: stringValue(record.source_record_entity_type),
      source_record_project_id: stringValue(record.source_record_project_id),
      valid_time_mode:
        record.valid_time_mode === "undated" ? "undated" : undefined,
      valid_from_column: stringValue(record.valid_from_column),
      valid_to_column: stringValue(record.valid_to_column),
      valid_from_date: stringValue(record.valid_from_date),
      valid_to_date: stringValue(record.valid_to_date),
      preserved: unmodeledFields(record, MODELED_RELATIONSHIP_KEYS),
    });
  }
  return out;
}

/** Whether a row finds its targets by identifier claim rather than a mapping. */
export function isIdentifierTarget(entry: RelationshipMappingDraft): boolean {
  return typeof entry.target_identifier_namespace === "string";
}

/** Whether a row's source column holds record ids whose claims are matched. */
export function readsSourceRecords(entry: RelationshipMappingDraft): boolean {
  return (
    isIdentifierTarget(entry) &&
    typeof entry.source_record_entity_type === "string"
  );
}

/** Keys a save refuses beside an identifier target; preserved ones are dropped. */
const MAPPING_ONLY_KEYS = [
  "join_table_id",
  "join_source_columns",
  "join_target_columns",
  "unresolved_target_policy",
];

/** Fields every saved entry carries, whatever its target. */
function sharedRelationshipConfig(
  entry: RelationshipMappingDraft,
): Record<string, unknown> {
  return {
    relationship_type: entry.relationship_type.trim(),
    source_value_format: entry.source_value_format,
    target_project_id: entry.target_project_id || undefined,
    valid_time_mode: entry.valid_time_mode,
    valid_from_column: entry.valid_from_column || undefined,
    valid_to_column: entry.valid_to_column || undefined,
    valid_from_date: entry.valid_from_date?.trim() || undefined,
    valid_to_date: entry.valid_to_date?.trim() || undefined,
  };
}

/** The saved entry for one row, or null while the row is unfinished. */
function relationshipToConfig(
  entry: RelationshipMappingDraft,
): Record<string, unknown> | null {
  if (!entry.relationship_type.trim()) return null;
  if (isIdentifierTarget(entry)) {
    if (
      !entry.source_columns[0] ||
      !entry.target_entity_type ||
      !entry.target_identifier_namespace ||
      (readsSourceRecords(entry) && !entry.source_record_entity_type)
    ) {
      return null;
    }
    const preserved = { ...entry.preserved };
    for (const key of MAPPING_ONLY_KEYS) delete preserved[key];
    return {
      ...preserved,
      ...sharedRelationshipConfig(entry),
      source_columns: entry.source_columns.slice(0, 1),
      target_entity_type: entry.target_entity_type,
      target_identifier_namespace: entry.target_identifier_namespace,
      ...(readsSourceRecords(entry)
        ? {
            source_record_entity_type: entry.source_record_entity_type,
            source_record_project_id:
              entry.source_record_project_id || undefined,
          }
        : {}),
    };
  }
  if (
    entry.source_columns.length === 0 ||
    entry.target_identity_columns.length === 0 ||
    !(entry.target_mapping_id || entry.target_datatable_id)
  ) {
    return null;
  }
  return {
    ...entry.preserved,
    ...sharedRelationshipConfig(entry),
    source_columns: entry.source_columns,
    target_identity_columns: entry.target_identity_columns,
    target_mapping_id: entry.target_mapping_id || undefined,
    target_datatable_id: entry.target_datatable_id || undefined,
    target_entity_type: entry.target_entity_type || undefined,
  };
}

export function relationshipMappingsToConfig(
  entries: RelationshipMappingDraft[],
): Record<string, unknown>[] {
  return entries.flatMap((entry) => {
    const config = relationshipToConfig(entry);
    return config ? [config] : [];
  });
}

/**
 * Active mappings that a row entity can point a relationship at. Any active
 * mapping is valid, including a hub entity built from the *same* DataTable
 * (e.g. recruits -> high school, both from one CSV) - the backend resolves a
 * same-table target from the same row. Only the entity currently being edited
 * is excluded (same DataTable + same entity type) to avoid a self-target.
 */
export function relationshipTargetCandidates(
  projectMappings: TabularOntologyMapping[],
  options: { datatableId: string; draftEntityType: string },
): TabularOntologyMapping[] {
  return projectMappings.filter(
    (mapping) =>
      mapping.status === "active" &&
      !(
        mapping.datatable_id === options.datatableId &&
        String(mapping.mapping_config.entity_type ?? "") ===
          options.draftEntityType
      ),
  );
}
