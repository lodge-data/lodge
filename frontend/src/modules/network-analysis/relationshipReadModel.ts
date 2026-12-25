import type {
  EntityDetail,
  GraphEdge,
  OntologyRelationshipSource,
} from "./types";
import { defineSourceText, getActiveLocale } from "@/lib/i18n";

type RelationshipLike = EntityDetail["relationships"][number] | GraphEdge;

export function relationshipStatusParts(rel: RelationshipLike): string[] {
  const source = relationshipSource(rel);
  const parts = [
    normalizeToken(rel.review_status),
    rel.confidence == null ? null : `${Math.round(rel.confidence * 100)}%`,
    normalizeToken(rel.freshness?.status),
    rel.evidence_count != null ? evidenceLabel(rel.evidence_count) : null,
    normalizeToken(rel.source_kind ?? source?.asset_kind),
  ].filter((part): part is string => Boolean(part));
  return dedupe(parts);
}

function relationshipSource(
  rel: RelationshipLike,
): OntologyRelationshipSource | undefined {
  if ("relationship_source" in rel) return rel.relationship_source ?? undefined;
  const maybe = rel.source;
  return maybe && typeof maybe === "object" ? maybe : undefined;
}

export function relationshipStatusLabel(rel: RelationshipLike): string {
  return relationshipStatusParts(rel).join(" · ");
}

export function relationshipTypeLabel(
  value: string | null | undefined,
): string {
  return value ? value.replace(/_/g, " ") : defineSourceText("relationship");
}

export function relationshipLocatorLabel(rel: RelationshipLike): string | null {
  const locators = rel.locators;
  if (!locators) return null;
  const parts = [];
  if (locators.source) parts.push("source locator");
  if (locators.output) parts.push("graph locator");
  if (locators.evidence.length > 0) {
    parts.push(`${locators.evidence.length} evidence locator`);
  }
  return parts.length > 0 ? parts.join(" · ") : null;
}

function evidenceLabel(count: number): string {
  return defineSourceText("{value0} evidence", { value0: count.toLocaleString(getActiveLocale()) });
}

function normalizeToken(value: string | null | undefined): string | null {
  if (!value) return null;
  return value.replace(/_/g, " ");
}

function dedupe(parts: string[]): string[] {
  const seen = new Set<string>();
  const out = [];
  for (const part of parts) {
    const key = part.toLowerCase();
    if (seen.has(key)) continue;
    seen.add(key);
    out.push(part);
  }
  return out;
}
