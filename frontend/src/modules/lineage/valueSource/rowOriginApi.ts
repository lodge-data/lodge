import { apiFetch } from "@/api/client";

/** One cell of a row, with its spreadsheet address when the row was synced
 *  from a sheet whose position was recorded. */
export interface RowOriginCell {
  column: string;
  value: unknown;
  /** "B12": the cell in the spreadsheet. */
  address?: string;
  /** Opens the spreadsheet at this cell, when its tab is known. */
  url?: string | null;
}

/** Where a synced spreadsheet row was read from. */
export interface RowOriginSheet {
  connector: {
    id: string;
    name: string;
    type: string;
    last_sync_at?: string | null;
    status?: string;
  } | null;
  file_id: string;
  file_name: string;
  tab: string | null;
  tab_id: number | null;
  row: number | null;
  first_column: number | null;
  file_url: string | null;
  tab_url: string | null;
  /** False for a row synced before rows recorded their sheet position. */
  position_recorded: boolean;
  in_latest_sync?: boolean | null;
  extraction_complete?: boolean | null;
  source_synced_at?: string | null;
}

/** What wrote the table the row is in. */
export interface RowOriginProducer {
  kind: string;
  id: string | null;
  name: string | null;
  /** "sql" or "python" for a transform. */
  language: string | null;
  last_run_at?: string | null;
}

/** One input row the row was built from. */
export interface RowOriginSourceRow {
  table_id: string;
  table_name: string;
  transaction_id: string | null;
  row_id: string;
}

export interface RowOriginInput {
  table_id: string;
  table_name: string;
  /** Whether any of this input's rows went into the row. */
  contributed: boolean;
  rows: number;
  unnamed_rows: number;
}

export type RowSourcesStatus = "recorded" | "untraced" | "not_recorded";

export interface RowOriginSources {
  status: RowSourcesStatus;
  /** Why the producer could not trace the row, when it could not. */
  reason: string | null;
  /** Every input row the row was built from, listed or not. */
  total: number;
  /** How many of them were stored by name. */
  listed: number;
  /** Rows in tables the reader may not see: counted, never named. */
  withheld: number;
  /** Input rows stored without an id: counted, never named. */
  unnamed: number;
  rows: RowOriginSourceRow[];
  next_offset: number | null;
  inputs: RowOriginInput[];
}

export interface RowOrigin {
  table: { id: string; name: string };
  transaction_id: string | null;
  found: boolean;
  committed_at?: string | null;
  is_current?: boolean | null;
  column_sources?: Record<
    string,
    {
      table_id: string;
      column: string;
      row_id?: string | null;
      transaction_id?: string | null;
    }[]
  >;
  producer: RowOriginProducer | null;
  row: {
    number: number;
    row_id: string | null;
    matching_rows: number;
    cells: RowOriginCell[];
  } | null;
  sheet: RowOriginSheet | null;
  sources: RowOriginSources | null;
}

/** How a row is named: by the identity a mapping matched it on, or by its id. */
export type RowSelector =
  | { tableId: string; rowKey: string; transactionId: string | null }
  | { tableId: string; rowId: string; transactionId: string | null };

/** One page of input rows per read. */
export const ROW_ORIGIN_PAGE = 50;

export function rowSelectorKey(selector: RowSelector): string {
  const row =
    "rowKey" in selector ? `key:${selector.rowKey}` : `id:${selector.rowId}`;
  return `${selector.tableId}|${selector.transactionId ?? ""}|${row}`;
}

/** One row, where it sits, what wrote it and the input rows it came from. */
export function fetchRowOrigin(
  selector: RowSelector,
  sourcesOffset: number,
  signal: AbortSignal,
): Promise<RowOrigin> {
  const query = new URLSearchParams({
    sources_offset: String(sourcesOffset),
    sources_limit: String(ROW_ORIGIN_PAGE),
  });
  if ("rowKey" in selector) query.set("row_key", selector.rowKey);
  else query.set("row_id", selector.rowId);
  if (selector.transactionId)
    query.set("as_of_transaction", selector.transactionId);
  return apiFetch<RowOrigin>(
    `/tables/${encodeURIComponent(selector.tableId)}/row-origin?${query}`,
    { signal },
  );
}
