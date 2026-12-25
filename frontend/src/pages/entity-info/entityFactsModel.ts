/**
 * The entity's facts as one scannable record: every value the profile holds,
 * every sourced claim, and every property the type declares, merged by
 * property name and sectioned by what the type's schema says about each.
 *
 * The schema has no explicit property groups, so sections come from what it
 * does declare: required properties identify the record, time-varying ones
 * change over time, and values the type does not declare are kept apart.
 * Within a section the schema's own property order holds.
 */

import { humanize } from "@/modules/network-analysis/entityDetailFacts";
import type {
  EntityProfileClaimGroup,
  PropertyProvenanceSummary,
} from "@/modules/network-analysis/types";

import type { TypeSchema } from "./propertySchema";

export type FactSectionId = "identity" | "details" | "over_time" | "undeclared";

export interface PropertySource {
  kind: string;
  id: string;
  name: string | null;
}

export interface EntityFact {
  name: string;
  label: string;
  value: unknown;
  section: FactSectionId;
  temporal: boolean;
  claim: EntityProfileClaimGroup | null;
  provenance: PropertyProvenanceSummary | null;
  sources: PropertySource[];
}

export interface FactSection {
  id: FactSectionId;
  facts: EntityFact[];
}

export interface EntityFactsModel {
  sections: FactSection[];
  empty: EntityFact[];
  /** Facts that hold a value; the empty ones are counted apart. */
  filledCount: number;
}

/** Names the profile header already presents with their own editors. */
const HEADER_PROPERTIES = new Set(["canonical_name", "context_summary"]);
const SECTION_ORDER: FactSectionId[] = ["identity", "details", "over_time", "undeclared"];

/** A property name as a label: words split on underscores and camel case,
 *  known acronyms kept, first letter capitalized. */
export function readableLabel(name: string): string {
  const words = humanize(name.replace(/([a-z])([A-Z])/g, "$1_$2"));
  return words.charAt(0).toUpperCase() + words.slice(1);
}

export function isEmptyFactValue(value: unknown): boolean {
  if (value === null || value === undefined) return true;
  if (typeof value === "string") return value.trim() === "";
  if (Array.isArray(value)) return value.every(isEmptyFactValue);
  if (typeof value === "object") return Object.keys(value).length === 0;
  return false;
}

export function buildEntityFacts({
  properties,
  claims,
  provenance,
  schema,
  sources,
  isHidden,
}: {
  properties: Record<string, unknown>;
  claims: readonly EntityProfileClaimGroup[];
  provenance: Record<string, PropertyProvenanceSummary> | null | undefined;
  schema: TypeSchema | null;
  sources: Record<string, PropertySource[]> | null;
  /** Names that read as technical or internal. One the type declares or a
   *  source asserted is the record's own fact and shows regardless. */
  isHidden: (name: string) => boolean;
}): EntityFactsModel {
  const claimsByName = new Map(claims.map((claim) => [claim.property_name, claim]));
  const declared = schema ? [...schema.properties.keys()] : [];
  const undeclared = [...new Set([...Object.keys(properties), ...claimsByName.keys()])]
    .filter((name) => !schema?.properties.has(name))
    .sort((a, b) => readableLabel(a).localeCompare(readableLabel(b)));
  const facts = [...declared, ...undeclared]
    .filter(
      (name) =>
        !HEADER_PROPERTIES.has(name) &&
        (schema?.properties.has(name) || claimsByName.has(name) || !isHidden(name)),
    )
    .map((name): EntityFact => {
      const claim = claimsByName.get(name) ?? null;
      const value = name in properties ? properties[name] : (claim?.current_value ?? null);
      return {
        name,
        label: readableLabel(name),
        value,
        section: sectionFor(name, schema),
        temporal: schema?.temporal.has(name) ?? false,
        claim,
        provenance: provenance?.[name] ?? null,
        sources: sources?.[name] ?? [],
      };
    });
  const filled = facts.filter((fact) => !isEmptyFact(fact));
  return {
    sections: SECTION_ORDER.map((id) => ({
      id,
      facts: filled.filter((fact) => fact.section === id),
    })).filter((section) => section.facts.length > 0),
    empty: facts.filter(isEmptyFact),
    filledCount: filled.length,
  };
}

/** A time-varying fact may hold no flat value yet still have a dated
 *  history, so only a non-temporal fact is empty for lack of a value. */
function isEmptyFact(fact: EntityFact): boolean {
  return !fact.temporal && isEmptyFactValue(fact.value);
}

function sectionFor(name: string, schema: TypeSchema | null): FactSectionId {
  const definition = schema?.properties.get(name);
  if (!definition) return "undeclared";
  if (definition.required) return "identity";
  if (schema?.temporal.has(name)) return "over_time";
  return "details";
}

/** Case-insensitive match on the label, property name, value text and
 *  source names, so a reader can find a fact by any of what they see. */
function factMatches(fact: EntityFact, query: string): boolean {
  const needle = query.trim().toLowerCase();
  if (!needle) return true;
  const haystack = [
    fact.label,
    fact.name,
    valueText(fact.value),
    ...fact.sources.map((source) => source.name ?? ""),
  ]
    .join("\n")
    .toLowerCase();
  return haystack.includes(needle);
}

export function filterEntityFacts(model: EntityFactsModel, query: string): EntityFactsModel {
  if (!query.trim()) return model;
  const sections = model.sections
    .map((section) => ({
      ...section,
      facts: section.facts.filter((fact) => factMatches(fact, query)),
    }))
    .filter((section) => section.facts.length > 0);
  return {
    sections,
    empty: model.empty.filter((fact) => factMatches(fact, query)),
    filledCount: sections.reduce((total, section) => total + section.facts.length, 0),
  };
}

function valueText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  if (Array.isArray(value)) return value.map(valueText).join("\n");
  if (typeof value === "object") return Object.values(value).map(valueText).join("\n");
  return "";
}

/** How many values the fact holds: list items, or distinct values its
 *  sources disagree on. One means a single, settled value. */
export function factValueCount(fact: EntityFact): number {
  const listed = Array.isArray(fact.value) ? fact.value.length : 1;
  const disagreeing = fact.claim?.has_conflict
    ? (fact.claim.value_fingerprint_count ?? fact.claim.value_fingerprints.length)
    : 1;
  return Math.max(listed, disagreeing);
}

/** Records behind the fact, preferring the exact per-property summary. */
export function factEvidenceCount(fact: EntityFact): number {
  return fact.provenance?.evidence_count ?? fact.claim?.evidence_count ?? 0;
}

/** How many facts hold a value, before the type's schema is known: the
 *  count the Facts tab shows next to its label. */
export function countEntityFacts(
  properties: Record<string, unknown>,
  claims: readonly EntityProfileClaimGroup[],
  isHidden: (name: string) => boolean,
): number {
  return buildEntityFacts({
    properties,
    claims,
    provenance: null,
    schema: null,
    sources: null,
    isHidden,
  }).filledCount;
}
