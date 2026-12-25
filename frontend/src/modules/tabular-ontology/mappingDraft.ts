import type {
  AggregationMode,
  TabularOntologyMapping,
  TabularOntologyProposal,
} from "./api";
import type { TimeSeriesPropertyEntry } from "./AggregationChoiceCard";
import {
  NUMERIC_TIME_SERIES_SHADOWS,
  TIME_SERIES_SHADOWS,
  type TimeSeriesShadow,
} from "./timeSeriesShadows";
import {
  INTERNAL_ROW_ID_COLUMN,
  humanizeName,
  isLodgeMetadataColumn,
  isOntologyPropertyName,
  slugifyEntityType,
  templateTokens,
  usesRowIdentity,
} from "./mappingColumns";
import {
  identifierClaimIssues,
  identityResolutionFromConfig,
  identityResolutionToConfig,
  type IdentityResolutionDraft,
} from "./mappingDraftIdentity";
import {
  isRecord,
  stringArray,
  stringValue,
  unmodeledFields,
  type PreservedFields,
} from "./mappingConfigValues";
import {
  relationshipMappingsFromConfig,
  relationshipMappingsToConfig,
  type RelationshipMappingDraft,
} from "./mappingDraftRelationships";

// Mirrors the mapping validator's accepted set in
// ``backend/modules/ontology/tabular_mapping/validation/core.py``. Keep the two
// in step: ``propertyType`` below coerces anything absent here to "string", so
// a type missing from this list is not merely unselectable in the editor --
// opening an existing mapping and saving it silently rewrites that property,
// and a ``geometry`` rewritten to ``string`` stops being placeable on the map.
export const PROPERTY_TYPES = [
  "string",
  "number",
  "boolean",
  "date",
  "datetime",
  "json",
  "url",
  "enum",
  "geometry",
] as const;

export type PropertyType = (typeof PROPERTY_TYPES)[number];

export interface PropertyMappingDraft {
  property: string;
  column: string;
  type: PropertyType;
  /** Unmodeled keys such as ``temporal``. */
  preserved?: PreservedFields;
}

export interface TabularMappingDraft extends IdentityResolutionDraft {
  entity_type: string;
  display_name: string;
  /**
   * "world" for real things resolution should deduplicate, "operational"
   * for process objects workflows create. Required by the backend when
   * activating a mapping whose entity type does not exist yet.
   */
  stratum: "world" | "operational";
  identity_columns: string[];
  name_column: string | null;
  name_template: string;
  property_mappings: PropertyMappingDraft[];
  relationship_mappings: RelationshipMappingDraft[];
  aggregation: AggregationMode;
  latest_recency_column: string | null;
  time_series_properties: TimeSeriesPropertyEntry[];
  /**
   * Column equality constraints. Only matching rows feed this mapping, so a
   * table with two rows per identity and date (an offense and a defense
   * line) becomes two mappings onto the same entity.
   */
  row_filter: RowFilterDraft[];
  /**
   * Top-level keys the editor does not model (schema_fingerprint,
   * allow_blank_identity_values, semantic_fact_lifts, observation_bindings,
   * property_provenance_mode, and the rest).
   */
  preserved: PreservedFields;
}

export interface RowFilterDraft {
  column: string;
  value: string;
  /** The stored operand, written back unchanged while ``value`` still shows it. */
  original?: boolean | number | string | null;
}

/** Keys mappingConfigFromDraft writes. Everything else rides in ``preserved``. */
const MODELED_CONFIG_KEYS = new Set([
  "entity_type",
  "display_name",
  "stratum",
  "identity_columns",
  "identity_resolution",
  "name_column",
  "name_template",
  "property_mappings",
  "relationship_mappings",
  "aggregation",
  "latest_recency_column",
  "time_series_properties",
  "row_filter",
]);
const MODELED_PROPERTY_KEYS = new Set(["property", "column", "type"]);

export function blankMappingDraft(datatableName: string): TabularMappingDraft {
  return {
    entity_type: slugifyEntityType(datatableName || "entity"),
    display_name: humanizeName(datatableName || "Entity"),
    stratum: "world",
    identity_columns: [],
    identity_global: false,
    identifier_claims: [],
    identity_resolution: null,
    name_column: null,
    name_template: "",
    property_mappings: [],
    relationship_mappings: [],
    aggregation: "row_per_entity",
    latest_recency_column: null,
    time_series_properties: [],
    row_filter: [],
    preserved: {},
  };
}

export function draftFromProposal(
  proposal: TabularOntologyProposal,
  fallbackName: string,
): TabularMappingDraft {
  return draftFromMappingConfig(proposal.mapping_config, fallbackName);
}

/**
 * A relationship may store any version of its target mapping; the server
 * resolves each to the version that holds the entities now. The editor
 * selects that version so the target picker shows what the mapping uses.
 */
export function draftFromMapping(
  mapping: TabularOntologyMapping,
  fallbackName: string,
): TabularMappingDraft {
  const currentTargets = new Map<string, string>();
  for (const projector of mapping.projector_status?.relationship_projectors ??
    []) {
    if (projector.target_mapping_id && projector.current_target_mapping_id) {
      currentTargets.set(
        projector.target_mapping_id,
        projector.current_target_mapping_id,
      );
    }
  }
  const draft = draftFromMappingConfig(mapping.mapping_config, fallbackName);
  return {
    ...draft,
    relationship_mappings: draft.relationship_mappings.map((entry) => {
      const current = entry.target_mapping_id
        ? currentTargets.get(entry.target_mapping_id)
        : undefined;
      return current ? { ...entry, target_mapping_id: current } : entry;
    }),
  };
}

export function draftFromMappingConfig(
  config: Record<string, unknown>,
  fallbackName: string,
): TabularMappingDraft {
  return {
    ...blankMappingDraft(fallbackName),
    entity_type:
      stringValue(config.entity_type) ??
      slugifyEntityType(fallbackName || "entity"),
    display_name:
      stringValue(config.display_name) ??
      humanizeName(fallbackName || "Entity"),
    stratum: config.stratum === "operational" ? "operational" : "world",
    identity_columns: stringArray(config.identity_columns),
    ...identityResolutionFromConfig(config.identity_resolution),
    name_column: stringValue(config.name_column),
    name_template: stringValue(config.name_template) ?? "",
    property_mappings: propertyMappings(config.property_mappings),
    relationship_mappings: relationshipMappingsFromConfig(
      config.relationship_mappings,
    ),
    aggregation: aggregationValue(config.aggregation),
    latest_recency_column: stringValue(config.latest_recency_column),
    time_series_properties: timeSeriesProperties(config.time_series_properties),
    row_filter: rowFilterEntries(config.row_filter),
    preserved: unmodeledFields(config, MODELED_CONFIG_KEYS),
  };
}

export function mappingConfigFromDraft(
  draft: TabularMappingDraft,
): Record<string, unknown> {
  const config: Record<string, unknown> = {
    ...draft.preserved,
    entity_type: draft.entity_type.trim(),
    display_name: draft.display_name.trim(),
    stratum: draft.stratum,
    identity_columns: draft.identity_columns,
    name_column: draft.name_column || null,
    property_mappings: draft.property_mappings
      .filter((entry) => entry.property.trim() && entry.column)
      .map((entry) => ({
        ...entry.preserved,
        property: entry.property.trim(),
        column: entry.column,
        type: entry.type,
      })),
    relationship_mappings: relationshipMappingsToConfig(
      draft.relationship_mappings,
    ),
    aggregation: draft.aggregation,
  };
  if (draft.name_template.trim()) {
    config.name_template = draft.name_template.trim();
  }
  if (draft.aggregation === "latest_per_identity") {
    config.latest_recency_column = draft.latest_recency_column || null;
  }
  if (draft.aggregation === "time_series") {
    config.time_series_properties = draft.time_series_properties;
  }
  const rowFilter = draft.row_filter.filter(
    (entry) =>
      entry.column && (entry.value.trim() !== "" || keepsOriginal(entry)),
  );
  if (rowFilter.length > 0) {
    config.row_filter = Object.fromEntries(
      rowFilter.map((entry) => [
        entry.column,
        keepsOriginal(entry) ? entry.original : rowFilterValue(entry.value),
      ]),
    );
  }
  const identityResolution = identityResolutionToConfig(draft);
  if (identityResolution) {
    config.identity_resolution = identityResolution;
  }
  return config;
}

/** Columns the backend lets an identifier claim read. */
export function claimableColumns(draft: TabularMappingDraft): string[] {
  const columns = draft.identity_columns.filter(
    (column) => column !== INTERNAL_ROW_ID_COLUMN,
  );
  for (const entry of draft.property_mappings) {
    if (entry.column && !columns.includes(entry.column)) {
      columns.push(entry.column);
    }
  }
  return columns;
}

function keepsOriginal(entry: RowFilterDraft): boolean {
  return (
    entry.original !== undefined &&
    entry.value === rowFilterText(entry.original)
  );
}

export function validateMappingDraft(
  draft: TabularMappingDraft,
  availableColumns: string[],
): string[] {
  const errors: string[] = [];
  if (!/^[a-zA-Z_][a-zA-Z0-9_]*$/.test(draft.entity_type.trim())) {
    errors.push(
      "Entity type must use letters, numbers, and underscores, and start with a letter or underscore.",
    );
  }
  if (!draft.display_name.trim()) {
    errors.push("Display name is required.");
  }
  if (draft.identity_columns.length === 0) {
    errors.push("Choose at least one identity column.");
  }
  for (const column of draft.identity_columns) {
    if (column === INTERNAL_ROW_ID_COLUMN) {
      continue;
    }
    if (!availableColumns.includes(column)) {
      errors.push(`Identity column ${column} is not on this table.`);
    }
  }
  if (draft.identity_global && usesRowIdentity(draft.identity_columns)) {
    errors.push(
      "Row identity is unique per row and cannot merge across tables.",
    );
  }
  if (draft.name_column && !availableColumns.includes(draft.name_column)) {
    errors.push(`Display column ${draft.name_column} is not on this table.`);
  }
  const unknownTokens = templateTokens(draft.name_template).filter(
    (column) => !availableColumns.includes(column),
  );
  if (unknownTokens.length > 0) {
    errors.push(
      `Display template references unknown columns: ${unknownTokens.join(", ")}.`,
    );
  }
  for (const [idx, property] of draft.property_mappings.entries()) {
    if (!property.property.trim()) {
      errors.push(`Property row ${idx + 1} needs a property name.`);
    } else if (!isOntologyPropertyName(property.property)) {
      errors.push(
        `Property row ${idx + 1} name must start with a lowercase letter and use only lowercase letters, numbers, and underscores.`,
      );
    }
    if (!property.column || !availableColumns.includes(property.column)) {
      errors.push(
        `Property row ${idx + 1} needs a source column from this table.`,
      );
    } else if (isLodgeMetadataColumn(property.column)) {
      errors.push(
        `Property row ${idx + 1} uses Lodge metadata column ${property.column}. Remove it or choose a source data column.`,
      );
    }
  }
  if (
    draft.aggregation === "latest_per_identity" &&
    !draft.latest_recency_column
  ) {
    errors.push("Latest per identity requires a recency column.");
  }
  if (
    draft.aggregation === "time_series" &&
    draft.time_series_properties.length === 0
  ) {
    errors.push("Time-series properties requires at least one property.");
  }
  for (const issue of identifierClaimIssues(
    draft.identifier_claims,
    claimableColumns(draft),
  )) {
    errors.push(issue.message);
  }
  return errors;
}

function propertyMappings(value: unknown): PropertyMappingDraft[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((entry): PropertyMappingDraft | null => {
      if (!entry || typeof entry !== "object") return null;
      const record = entry as Record<string, unknown>;
      const column = stringValue(record.column) ?? "";
      const property = stringValue(record.property) ?? column;
      return {
        property,
        column,
        type: propertyType(record.type),
        preserved: unmodeledFields(record, MODELED_PROPERTY_KEYS),
      };
    })
    .filter((entry) => !isLodgeMetadataColumn(entry?.column ?? ""))
    .filter((entry): entry is PropertyMappingDraft => entry !== null);
}

function timeSeriesProperties(value: unknown): TimeSeriesPropertyEntry[] {
  if (!Array.isArray(value)) return [];
  return value
    .map((entry) => {
      if (!entry || typeof entry !== "object") return null;
      const record = entry as Record<string, unknown>;
      const valueType = timeSeriesType(record.value_type);
      return {
        property: stringValue(record.property) ?? "",
        timestamp_column: stringValue(record.timestamp_column) ?? "",
        value_column: stringValue(record.value_column) ?? "",
        value_type: valueType,
        shadow: timeSeriesShadow(record.shadow, valueType),
      };
    })
    .filter((entry): entry is TimeSeriesPropertyEntry => entry !== null);
}

function timeSeriesShadow(
  value: unknown,
  valueType: TimeSeriesPropertyEntry["value_type"],
): TimeSeriesShadow {
  const shadow = TIME_SERIES_SHADOWS.includes(value as TimeSeriesShadow)
    ? (value as TimeSeriesShadow)
    : "latest";
  return valueType !== "number" && NUMERIC_TIME_SERIES_SHADOWS.includes(shadow)
    ? "latest"
    : shadow;
}

function rowFilterEntries(value: unknown): RowFilterDraft[] {
  if (!isRecord(value)) return [];
  return Object.entries(value)
    .filter(([column]) => column.trim() !== "")
    .map(([column, raw]) => {
      const original =
        raw === null || ["boolean", "number", "string"].includes(typeof raw)
          ? (raw as RowFilterDraft["original"])
          : undefined;
      return { column, value: rowFilterText(raw), original };
    });
}

function rowFilterText(raw: unknown): string {
  return raw === null || raw === undefined ? "" : String(raw);
}

/** Booleans and integers are sent typed so the stored filter matches the column. */
export function rowFilterValue(raw: string): boolean | number | string {
  const text = raw.trim();
  const lowered = text.toLowerCase();
  if (lowered === "true" || lowered === "false") return lowered === "true";
  if (/^-?\d+$/.test(text)) return Number(text);
  return text;
}

function propertyType(value: unknown): PropertyType {
  return PROPERTY_TYPES.includes(value as PropertyType)
    ? (value as PropertyType)
    : "string";
}

function aggregationValue(value: unknown): AggregationMode {
  return value === "latest_per_identity" ||
    value === "aggregate_per_identity" ||
    value === "time_series"
    ? value
    : "row_per_entity";
}

function timeSeriesType(value: unknown): TimeSeriesPropertyEntry["value_type"] {
  return value === "number" ||
    value === "boolean" ||
    value === "datetime" ||
    value === "string"
    ? value
    : "number";
}
