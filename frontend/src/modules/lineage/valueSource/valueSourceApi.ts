import { apiFetch } from "@/api/client";
import type { PropertyProvenanceResponse } from "@/modules/network-analysis/types";
import { fetchFullUpstream, type AssetTraceResponse, type LineageResponse } from "../api";
import type { ValueRef } from "./valueMenuRequest";

/** One entity as the batch read returns it, projected to some properties. */
export interface ValueRecord {
  id: string;
  canonical_name?: string | null;
  entity_type?: string | null;
  properties?: Record<string, unknown>;
}

/** What produced a source table, as far as its reader may see. */
export interface TableLineage {
  name: string;
  updatedAt: string | null;
  mapping: { id: string; name: string; version: number } | null;
  connector: { id: string; name: string; lastSyncAt: string | null } | null;
  /** How the table was made from the sources recorded on it, each method
   *  once, when its editor recorded them. */
  methods: string[];
  /** Some piece was refused or missing, so the chain may be incomplete. */
  partial: boolean;
}

const PROVENANCE_PAGE = 50;
/** Every id placed in a path is encoded, whoever supplied it. */
const seg = encodeURIComponent;

function subject(ref: ValueRef): { kind: "entity" | "relationship"; id: string } {
  return ref.relationshipId
    ? { kind: "relationship", id: ref.relationshipId }
    : { kind: "entity", id: ref.entityId as string };
}

/** Every asset upstream of the value, back to its original sources. */
export function fetchValueChain(ref: ValueRef, signal: AbortSignal): Promise<LineageResponse> {
  const { kind, id } = subject(ref);
  return fetchFullUpstream(kind, id, signal);
}

export function fetchValueUpstream(
  ref: ValueRef,
  signal: AbortSignal,
): Promise<AssetTraceResponse> {
  const { kind, id } = subject(ref);
  return apiFetch<AssetTraceResponse>(
    `/assets/${seg(kind)}/${seg(id)}/upstream-evidence`,
    { signal },
  );
}

/** One page of a property's provenance records. Relationship provenance is
 *  a single bounded read without pages. */
export function fetchValueProvenance(
  ref: ValueRef & { property: string },
  cursor: string | null,
  signal?: AbortSignal,
): Promise<PropertyProvenanceResponse> {
  const { kind, id } = subject(ref);
  const query = new URLSearchParams({ limit: String(PROVENANCE_PAGE) });
  if (cursor && kind === "entity") query.set("cursor", cursor);
  const base = kind === "entity" ? "entities" : "relationships";
  return apiFetch<PropertyProvenanceResponse>(
    `/ontology/${base}/${seg(id)}/properties/${encodeURIComponent(ref.property)}/provenance?${query}`,
    { signal },
  );
}

/** Entities by id, each projected to `fields`. Merged records are not
 *  canonical, so the read includes every record the caller may see. */
export async function fetchValueRecords(
  projectId: string,
  entityIds: string[],
  fields: string[],
  signal: AbortSignal,
): Promise<ValueRecord[]> {
  const result = await apiFetch<{ items: ValueRecord[] }>(
    `/ontology/entities/batch?project_id=${encodeURIComponent(projectId)}`,
    {
      method: "POST",
      body: JSON.stringify({
        entity_ids: entityIds,
        fields,
        // Names alone need only the identity columns.
        view: fields.length ? "full" : "summary",
        include_all: true,
      }),
      signal,
    },
  );
  return result.items ?? [];
}

/** One entity record, including one merged into another. The batch read
 *  answers only for live records, so merged ones are read one at a time. */
export function fetchEntityRecord(entityId: string, signal: AbortSignal): Promise<ValueRecord> {
  return apiFetch<ValueRecord>(`/ontology/entities/${encodeURIComponent(entityId)}`, { signal });
}

/** A source row's 1-based position and its cells, in the table's current
 *  version. */
export async function fetchSourceRow(
  tableId: string,
  rowKey: string,
  signal: AbortSignal,
): Promise<{ number: number | null; cells: Record<string, unknown> | null }> {
  const locator = encodeURIComponent(JSON.stringify({ row_key: rowKey }));
  const [position, preview] = await Promise.all([
    apiFetch<{ first_row_index: number | null }>(
      `/tables/${seg(tableId)}/source-row?row_key=${encodeURIComponent(rowKey)}`,
      { signal },
    ),
    apiFetch<{ rows: Record<string, unknown>[] }>(
      `/tables/${seg(tableId)}/preview?limit=1&locator=${locator}`,
      { signal },
    ),
  ]);
  return {
    number: position.first_row_index === null ? null : position.first_row_index + 1,
    cells: preview.rows[0] ?? null,
  };
}

interface TableRead {
  display_name: string;
  connector_config_id: string | null;
}
interface MappingRead {
  id: string;
  name: string;
  version: number;
  status: string;
}

interface TableDerivationRead {
  sources: { method: string | null }[];
}

function settled<T>(result: PromiseSettledResult<T>): T | null {
  return result.status === "fulfilled" ? result.value : null;
}

/** The mapping, table version and connector behind one source table; the
 *  assets upstream of it come from the value's chain. `mappingId` is the
 *  mapping a provenance record names; without one the table's active
 *  mapping is used. */
export async function fetchTableLineage(
  projectId: string,
  tableId: string,
  mappingId: string | null,
  signal: AbortSignal,
): Promise<TableLineage> {
  // Only the connector read waits on the table; the rest start at once.
  const tableRead = apiFetch<TableRead>(
    `/tables/${seg(tableId)}?columns_limit=0&include_maintenance=false`,
    { signal },
  );
  const [versions, mapping, connector, derivation] = await Promise.allSettled([
    apiFetch<{ committed_at: string | null }[]>(`/tables/${seg(tableId)}/transactions?limit=1`, {
      signal,
    }),
    mappingId
      ? apiFetch<MappingRead>(`/ontology/tabular/mappings/${seg(mappingId)}`, { signal })
      : apiFetch<MappingRead[]>(
          `/projects/${seg(projectId)}/ontology/tabular/mappings?datatable_id=${seg(tableId)}`,
          { signal },
        ).then((mappings) => mappings.find((item) => item.status === "active") ?? null),
    tableRead.then((table) =>
      table.connector_config_id
        ? apiFetch<{ id: string; display_name: string; last_sync_at: string | null }>(
            `/connectors/${seg(table.connector_config_id)}`,
            { signal },
          )
        : null,
    ),
    apiFetch<TableDerivationRead>(`/tables/${seg(tableId)}/derived-from`, { signal }),
  ]);
  const table = await tableRead;
  const mappingRead = settled(mapping);
  const connectorRead = settled(connector);
  return {
    name: table.display_name,
    updatedAt: settled(versions)?.[0]?.committed_at ?? null,
    mapping: mappingRead
      ? { id: mappingRead.id, name: mappingRead.name, version: mappingRead.version }
      : null,
    connector: connectorRead
      ? {
          id: connectorRead.id,
          name: connectorRead.display_name,
          lastSyncAt: connectorRead.last_sync_at,
        }
      : null,
    methods: [
      ...new Set(
        (settled(derivation)?.sources ?? []).flatMap((source) => (source.method ? [source.method] : [])),
      ),
    ],
    partial: [versions, mapping, connector, derivation].some(
      (result) => result.status === "rejected",
    ),
  };
}
