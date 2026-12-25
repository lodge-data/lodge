import type { LocalizedText } from "@/lib/i18n";
import { defineText, localizeText } from "@/lib/i18n";
export interface RawObservationGroup {
  observation_kind: string;
  normalized_name: string;
  display_name: string;
  count: number;
  first_seen: string;
  last_seen: string;
  sample_contexts: string[];
  sample_source_asset_ids: string[];
}

export interface RawObservationGroupList {
  groups: RawObservationGroup[];
  truncated: boolean;
}

export const UNBOUND_KIND_FILTERS = [
  {
    key: "all",
    label: defineText("All kinds"),
    kinds: [
      "entity_type",
      "relationship_type",
      "entity_property",
      "relationship_property",
      "record_parse_failure",
      "relation_parse_failure",
      "relation_predicate_unresolved",
      "relation_endpoint_unbound",
    ],
  },
  { key: "entity", label: defineText("Entity types"), kinds: ["entity_type"] },
  {
    key: "relationship",
    label: defineText("Relationship types"),
    kinds: ["relationship_type"],
  },
  {
    key: "property",
    label: defineText("Properties"),
    kinds: ["entity_property", "relationship_property"],
  },
  {
    key: "parse",
    label: defineText("Parse failures"),
    kinds: ["record_parse_failure", "relation_parse_failure"],
  },
  {
    key: "relation_drops",
    label: defineText("Dropped relations"),
    kinds: ["relation_predicate_unresolved", "relation_endpoint_unbound"],
  },
] as const;

export type UnboundKindFilter = (typeof UNBOUND_KIND_FILTERS)[number]["key"];

const KIND_LABELS: Record<string, LocalizedText> = {
  entity_type: defineText("entity type"),
  relationship_type: defineText("relationship type"),
  entity_property: defineText("entity property"),
  relationship_property: defineText("relation property"),
  record_parse_failure: defineText("record parse failure"),
  relation_parse_failure: defineText("relation parse failure"),
  relation_predicate_unresolved: defineText("unresolved predicate"),
  relation_endpoint_unbound: defineText("unbound relation endpoint"),
};

export function kindLabel(kind: string): string {
  return localizeText(KIND_LABELS[kind] ?? kind.replace(/_/g, " "));
}

export function isParseFailureKind(kind: string): boolean {
  return kind === "record_parse_failure" || kind === "relation_parse_failure";
}

// Property observations bind against the property vocabulary via
// bind-property (create/reuse a definition, learn the raw key as an
// alias, migrate stored values); they never promote/bind as types.
export function isPropertyKind(kind: string): boolean {
  return kind === "entity_property" || kind === "relationship_property";
}

// Relationship-side groups promote/bind against the relationship vocabulary;
// everything else targets entity types. Mirrors the backend bind mapping.
export function isRelationshipKind(kind: string): boolean {
  return (
    kind === "relationship_type" ||
    kind === "relation_parse_failure" ||
    kind === "relation_predicate_unresolved"
  );
}

// A raw surface like "Football Team" becomes a stable identifier
// ("football_team"): lowercase snake_case starting with a letter.
export function typeNameFromSurface(surface: string): string {
  return surface
    .toLowerCase()
    .replace(/[^a-z0-9]+/g, "_")
    .replace(/^[^a-z]+/, "")
    .replace(/_+$/g, "")
    .slice(0, 64);
}

export function displayNameFromSurface(surface: string): string {
  const cleaned = surface.replace(/[_\s]+/g, " ").trim();
  if (!cleaned) return "";
  return cleaned
    .split(" ")
    .map((word) => word.charAt(0).toUpperCase() + word.slice(1))
    .join(" ")
    .slice(0, 128);
}

export const VOCABULARY_UPDATED_TOAST =
  "Vocabulary updated - re-run extraction on affected documents";
