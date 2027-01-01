/**
 * Reads that take any record type, for the screens that show the whole project. An app about
 * particular types names them through ./records instead, and its public link then gives out
 * those types only. Delete this file with those screens.
 */
import {
  countEntities,
  getEntities,
  getEntitiesRelationships,
  listEntityTypes,
  searchEntities,
} from '@lodge/sdk';
import { compareText } from './format';
import type { Property, Row } from './records';

export type RecordType = {
  name: string;
  display_name: string;
  icon?: string | null;
  color?: string | null;
  properties: Property[];
  count: number;
};

/** One record linked to another, seen from the record it was asked for. */
export type LinkedRecord = {
  id: string;
  name: string;
  type: string;
  relationship: string;
  outgoing: boolean;
};

/** The record types that hold records, the smallest first. */
export async function loadTypes(): Promise<RecordType[]> {
  const types = (await listEntityTypes()).filter(
    (type: { deprecated?: boolean }) => !type.deprecated,
  ) as RecordType[];
  const counted = await Promise.all(
    types.map(async (type) => ({
      ...type,
      count: (await countEntities({ entityType: type.name, includeAll: true })) as number,
    })),
  );
  return counted
    .filter((type) => type.count > 0)
    .sort((a, b) => a.count - b.count || compareText(a.display_name, b.display_name));
}

/** Records of a type whose name matches, searched in Lodge: for types too large to load. */
export async function searchRecords(type: string, query: string, fields: string[]) {
  const found = await searchEntities({ query, entityTypes: [type], limit: 200, includeAll: true });
  const ids = found.items.map((item: { id: string }) => item.id);
  const rows = ids.length ? await getEntities(ids, { fields, includeAll: true }) : [];
  return { rows: rows as Row[], total: found.total as number };
}

/** The records linked to each record. `complete` is false when a record has more than were read. */
export async function loadLinked(
  ids: string[],
): Promise<Map<string, { links: LinkedRecord[]; complete: boolean }>> {
  const batches: string[][] = [];
  for (let start = 0; start < ids.length; start += 200) batches.push(ids.slice(start, start + 200));
  const pages = await Promise.all(
    batches.map((batch) => getEntitiesRelationships(batch, { limitPerEntity: 100 })),
  );
  const found = new Map<string, { links: LinkedRecord[]; complete: boolean }>();
  for (const group of pages.flatMap((page) => page.items)) {
    const links: LinkedRecord[] = [];
    for (const link of group.items) {
      const outgoing = link.from_entity_id === group.entityId;
      const other = outgoing ? link.to_entity : link.from_entity;
      if (!other) continue;
      links.push({
        id: other.id,
        name: other.name,
        type: other.entity_type,
        relationship: link.relationship_type,
        outgoing,
      });
    }
    found.set(group.entityId, { links, complete: !group.hasMore });
  }
  return found;
}
