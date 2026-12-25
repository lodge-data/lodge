import { apiFetch } from "@/api/client";
import { ApiRequestError } from "@/api/response";

/** One synced table and column a mapped property's value is read from. */
export interface SourceWritebackColumn {
  datatable_id: string;
  column: string;
}

/** How one mapped property reaches its source cells. `inverse_values` maps a
 * Lodge value to the value written into the source (a transform's reverse). */
export interface SourceWritebackProperty {
  sources: SourceWritebackColumn[];
  inverse_values: Record<string, unknown>;
}

export type SourceWritebackConflictPolicy = "refuse" | "lodge_wins";

export interface SourceWritebackSettings {
  conflict: SourceWritebackConflictPolicy;
  properties: Record<string, SourceWritebackProperty>;
}

export interface SourceWritebackState {
  mapping_id: string;
  settings: SourceWritebackSettings;
  /** The mapping's property targets and the column each is read from. */
  properties: { property: string; column: string }[];
  row_addressable_connector_types: string[];
  /** Edits kept in Lodge but not yet written to their source. */
  open_count: number;
  /** Display names of the tables the settings name, when the server sends them. */
  table_names?: Record<string, string>;
}

/** A source column found by following a property's row lineage, with the
 * value pairs observed between what Lodge holds and what the source holds. */
export interface SourceWritebackSuggestion {
  datatable_id: string;
  table_name: string;
  column: string;
  inverse_values: Record<string, unknown>;
  observed: { lodge_value: unknown; source_value: unknown; rows: number }[];
  agreement: number;
}

export interface SourceWritebackLedgerItem {
  id: string;
  created_at: string;
  entity_id: string | null;
  property: string;
  status: string;
  reason: string | null;
  location: string | null;
  location_url?: string | null;
  connector_type: string | null;
  read_value: unknown;
  lodge_value: unknown;
  source_value: unknown;
  source_current_value: unknown;
  operation_run_id: string | null;
  resolved_at: string | null;
}

export type SourceWritebackStatus =
  | "written"
  | "overwritten"
  | "unchanged"
  | "not_written"
  | "queued"
  | "refused"
  | "conflict_refused";

/** What happened to the source cells one edited value came from. */
export interface SourceWritebackOutcome {
  property: string;
  mapping_id: string;
  mapping_name: string;
  status: SourceWritebackStatus;
  message: string | null;
  locations: string[];
  location_urls?: string[];
  lodge_value: unknown;
  source_value: unknown;
  read_value: unknown;
  source_current_values: string[];
  writeback_id: string | null;
  deferred_on_branch?: boolean;
}

function base(mappingId: string) {
  return `/ontology/tabular/mappings/${encodeURIComponent(mappingId)}`;
}

export function getSourceWriteback(mappingId: string) {
  return apiFetch<SourceWritebackState>(`${base(mappingId)}/source-writeback`);
}

export function saveSourceWriteback(
  mappingId: string,
  settings: SourceWritebackSettings,
) {
  return apiFetch<SourceWritebackState>(`${base(mappingId)}/source-writeback`, {
    method: "PUT",
    body: JSON.stringify(settings),
  });
}

export function suggestSourceWriteback(mappingId: string, property: string) {
  const query = new URLSearchParams({ property });
  return apiFetch<{
    property: string;
    suggestions: SourceWritebackSuggestion[];
  }>(`${base(mappingId)}/source-writeback/suggestions?${query.toString()}`);
}

export function listOpenSourceWritebacks(mappingId: string, offset = 0) {
  return apiFetch<{
    items: SourceWritebackLedgerItem[];
    limit: number;
    has_more: boolean;
  }>(
    `${base(mappingId)}/source-writebacks?open_only=true${offset ? `&offset=${offset}` : ""}`,
  );
}

export function retrySourceWriteback(writebackId: string) {
  return apiFetch<{ source_writeback: SourceWritebackOutcome[] }>(
    `/ontology/tabular/source-writebacks/${encodeURIComponent(writebackId)}/retry`,
    { method: "POST" },
  );
}

/** A value as one line of plain text: empty for nothing, words for true/false. */
export function writebackValueText(value: unknown): string {
  if (value === null || value === undefined) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  if (Array.isArray(value)) return value.map(writebackValueText).join(", ");
  if (typeof value === "object" && "value" in value) {
    return writebackValueText((value as { value: unknown }).value);
  }
  if (typeof value === "object") {
    return Object.entries(value)
      .map(([key, item]) => `${key}: ${writebackValueText(item)}`)
      .join(", ");
  }
  return String(value);
}

/** Human-readable preview of a planned or recorded source cell change, e.g.
 * `Acme Service Requests / Requests Sheet, cell D12: Work Scoped → Scheduled`. */
export function formatWritebackCellPreview(item: {
  location?: string | null;
  locations?: string[];
  read_value?: unknown;
  source_value?: unknown;
  lodge_value?: unknown;
  property?: string;
}): string {
  const where =
    item.location ||
    (item.locations && item.locations.length > 0 ? item.locations.join(", ") : "") ||
    item.property ||
    "";
  const next = writebackValueText(
    item.source_value !== undefined && item.source_value !== null
      ? item.source_value
      : item.lodge_value,
  );
  const prev = writebackValueText(item.read_value);
  const change = prev ? `${prev} → ${next || "empty"}` : `→ ${next || "empty"}`;
  return where ? `${where}: ${change}` : change;
}

/** The write-back outcomes of an edit Lodge refused (409), or null when the
 * error is anything else. The refusal names both values: the edit as
 * `lodge_value` and, for a conflict, the source's own in
 * `source_current_values`. */
export function sourceWritebackRefusal(
  error: unknown,
): { message: string; outcomes: SourceWritebackOutcome[] } | null {
  if (!(error instanceof ApiRequestError) || error.status !== 409) return null;
  const detail = error.rawDetail;
  if (!detail || typeof detail !== "object") return null;
  const { message, source_writeback: outcomes } = detail as {
    message?: unknown;
    source_writeback?: unknown;
  };
  if (!Array.isArray(outcomes) || outcomes.length === 0) return null;
  return {
    message: typeof message === "string" ? message : error.message,
    outcomes: outcomes as SourceWritebackOutcome[],
  };
}
