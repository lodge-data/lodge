import type { EntityDetail } from "@/modules/network-analysis/types";

/** Append a page, dropping anything already on screen. The server pages over
 *  canonical rows and drops the ones it cannot hydrate, so a page can overlap
 *  the one before it. */
export function mergeRelationshipRows(
  current: EntityDetail["relationships"],
  incoming: EntityDetail["relationships"],
): EntityDetail["relationships"] {
  const seen = new Set(current.map((row) => row.id).filter(Boolean));
  return [
    ...current,
    ...incoming.filter((row) => !row.id || !seen.has(row.id)),
  ];
}

/** A profile groups records only when they describe the same directed link
 * during the same validity interval. Keep the records for provenance and edits. */
export function groupRelationshipRows(rows: EntityDetail["relationships"], projectId?: string) {
  const groups = new Map<string, EntityDetail["relationships"]>();
  for (const row of rows) {
    const key = JSON.stringify([
      row.entity_project_id ?? projectId,
      row.entity_id,
      row.direction,
      row.relationship_type,
      row.valid_from ?? null,
      row.valid_to ?? null,
    ]);
    const group = groups.get(key);
    if (group) group.push(row);
    else groups.set(key, [row]);
  }
  return groups;
}
