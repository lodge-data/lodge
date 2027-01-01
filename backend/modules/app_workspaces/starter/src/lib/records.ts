/** Reads the project's records with @lodge/sdk. */
import { listEntities, listRelationships } from '@lodge/sdk';
import { compareText, nameOf } from './format';

export type Property = { name: string; type: string; display_name?: string };

export type Row = {
  id: string;
  canonical_name?: string;
  entity_type?: string;
  properties?: Record<string, unknown>;
};

export type Link = {
  id: string;
  relationship_type: string;
  from_entity_id: string;
  to_entity_id: string;
  properties?: Record<string, unknown>;
};

/** Every record of a type (or the first `max`), with only the named properties, by name. */
export async function loadRecords(
  entityType: string,
  fields: string[],
  max = Number.POSITIVE_INFINITY,
): Promise<Row[]> {
  const rows: Row[] = [];
  let offset = 0;
  for (;;) {
    const limit = Math.min(5000, max - rows.length);
    const page = await listEntities({ entityType, fields, limit, offset, includeAll: true });
    rows.push(...(page.items as Row[]));
    if (!page.hasMore || rows.length >= max) break;
    offset = page.nextOffset ?? offset + page.items.length;
  }
  return rows.sort((a, b) => compareText(nameOf(a), nameOf(b)));
}

/** Every link of one kind: { from_entity_id, to_entity_id } pairs to join records with. */
export async function loadLinks(relationshipType: string): Promise<Link[]> {
  const links: Link[] = [];
  let offset = 0;
  for (;;) {
    const page = await listRelationships({ relationshipType, limit: 1000, offset });
    links.push(...(page.items as Link[]));
    if (!page.hasMore) return links;
    offset = page.nextOffset ?? offset + page.items.length;
  }
}
