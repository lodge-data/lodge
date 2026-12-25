import { apiFetch } from "@/api/client";

/** An open problem on an asset a type's records come from. */
export interface AppDataAlert {
  /** `failure`: the latest run or sync failed. `layout`: the source's columns
   *  changed. `freshness`: newer source data has not reached the table. */
  kind: "failure" | "layout" | "freshness";
  label: string;
  reason: string | null;
  occurred_at: string | null;
}

/** An asset upstream of a mapped table: a connector, Lodge sheet, transform,
 *  pipeline, table, document or file. Only assets the viewer may read. */
export interface AppDataOrigin {
  kind: string;
  id: string;
  name: string;
  /** Where a connector found the rows of this table (a sheet tab, a path). */
  detail: string | null;
  refreshed_at: string | null;
  /** Steps above the mapped table; 1 feeds it directly. */
  depth: number;
  /** Ids of the assets in this chain, or the mapped table, this one feeds. */
  feeds: string[];
  /** The registered source a connector reads (`gmail`, `quo`); else null. */
  connector_type: string | null;
}

export interface AppDataTable {
  id: string;
  name: string;
  row_count: number;
  refreshed_at: string | null;
  /** Where its connector found the rows: a sheet tab, a file path, a stream. */
  source_path: string | null;
}

/** One mapping that fills a type, its table and what feeds the table. */
export interface AppDataSource {
  mapping_id: string;
  mapping_name: string;
  refreshed_at: string | null;
  refresh_paused: boolean;
  /** Null when the viewer may not read the table. */
  table: AppDataTable | null;
  origins: AppDataOrigin[];
  /** Upstream assets the viewer may not read: counted, never named. */
  withheld_origins: number;
  /** Upstream assets hidden only while their access is re-checked: counted, never named. */
  updating_origins: number;
  layout_problem: string | null;
  /** The table is hidden only while its access is re-checked after its data changed. */
  table_access_updating: boolean;
}

export interface AppDataProperty {
  name: string;
  display_name: string;
  in_code: boolean;
  last_read_at: string | null;
}

/** One side of a link type: the record type it connects. */
export interface AppDataLinkEnd {
  name: string;
  display_name: string;
  icon: string | null;
  color: string | null;
}

export interface AppDataType {
  kind: "entity_type" | "relationship_type";
  name: string;
  display_name: string;
  description: string | null;
  icon: string | null;
  color: string | null;
  /** Records of a record type the viewer may count; null for link types. */
  record_count: number | null;
  /** The record types a link type connects; null for record types. */
  link_from: AppDataLinkEnd | null;
  link_to: AppDataLinkEnd | null;
  in_code: boolean;
  /** When the published app's visitors last read it; null if never recorded. */
  last_read_at: string | null;
  properties: AppDataProperty[];
  sources: AppDataSource[];
  /** Mappings filling it that the viewer may not read. */
  withheld_sources: number;
  alerts: AppDataAlert[];
}

export interface AppDataProject {
  project_id: string;
  /** Null when the viewer may not open the project. */
  name: string | null;
  role: "app" | "source";
  readable: boolean;
  types: AppDataType[];
}

/** Everything from the ontology one app reads, and where each piece comes from. */
export interface AppData {
  lineage_included: boolean;
  app_name: string;
  revision: number | null;
  published_at: string | null;
  /** False when there is no published bundle or it was too large to scan. */
  bundle_scanned: boolean;
  /** When the first visitor read was recorded; null before any. */
  first_recorded_at: string | null;
  projects: AppDataProject[];
  /** Type names in the code that no project the viewer can open defines. */
  unmatched: { kind: "entity_type" | "relationship_type"; name: string }[];
}

export function appDataPath(projectId: string, workspaceId: string): string {
  return `/projects/${encodeURIComponent(projectId)}/apps/${encodeURIComponent(workspaceId)}/data`;
}

/** One read of the app data report; `query` picks how much of it to compute. */
function fetchAppReport(
  workspaceId: string,
  query: Record<string, string>,
  signal?: AbortSignal,
): Promise<AppData> {
  const search = new URLSearchParams(query).toString();
  const path = `/app-workspaces/${encodeURIComponent(workspaceId)}/data`;
  return apiFetch<AppData>(search ? `${path}?${search}` : path, { signal });
}

export function fetchAppData(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<AppData> {
  return fetchAppReport(workspaceId, {}, signal);
}

/** Usage first; source chains are fetched only when a type is opened. */
export function fetchAppDataUsage(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<AppData> {
  return fetchAppReport(workspaceId, { include_sources: "false" }, signal);
}

/** Every used type's direct source tables, without tracing what feeds them. */
export function fetchAppDirectSources(
  workspaceId: string,
  signal?: AbortSignal,
): Promise<AppData> {
  return fetchAppReport(workspaceId, { include_lineage: "false" }, signal);
}

export function fetchAppTypeSources(
  workspaceId: string,
  typeName: string,
  signal?: AbortSignal,
): Promise<AppData> {
  return fetchAppReport(
    workspaceId,
    { include_lineage: "false", source_type: typeName },
    signal,
  );
}

export function fetchAppSourceHistory(
  workspaceId: string,
  typeName: string,
  mappingId: string,
  signal?: AbortSignal,
): Promise<AppData> {
  return fetchAppReport(
    workspaceId,
    { source_type: typeName, source_mapping_id: mappingId },
    signal,
  );
}
