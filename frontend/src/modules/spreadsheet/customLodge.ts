/**
 * Helpers for the spreadsheet workbook's ``custom.lodge`` slot.
 *
 * The seed path on the backend (``_seed_state_from_datatable``)
 * writes server-authored metadata into the Univer workbook's
 * ``custom.lodge`` field so the spreadsheet UI can wire cross-
 * workspace filters without a separate query for every selection
 * change. Both ``data_table_id`` (used as a stable handle the
 * cross-filter publish stamps onto each entry) and ``row_ids`` (the
 * per-row ``__row_id`` plumbing) live there.
 *
 * The slot is server-only-writable: ``_preserve_server_lodge_custom``
 * on the backend strips any client-supplied ``custom.lodge`` and
 * restores the seed-time value on every state_json write surface
 * (PATCH, action, realtime materialize). This module just provides
 * the read side.
 */

export interface LodgeCustomSlot {
  data_table_id: string | null;
  row_ids: string[] | null;
  view_mode: "server_backed" | null;
  total_rows: number | null;
  columns: string[] | null;
}

export function readLodgeCustomSlot(stateJson: unknown): LodgeCustomSlot {
  const empty: LodgeCustomSlot = {
    data_table_id: null,
    row_ids: null,
    view_mode: null,
    total_rows: null,
    columns: null,
  };
  if (!stateJson || typeof stateJson !== "object") return empty;
  const custom = (stateJson as { custom?: unknown }).custom;
  if (!custom || typeof custom !== "object") return empty;
  const lodge = (custom as { lodge?: unknown }).lodge;
  if (!lodge || typeof lodge !== "object") return empty;
  const obj = lodge as {
    data_table_id?: unknown;
    row_ids?: unknown;
    view_mode?: unknown;
    total_rows?: unknown;
    columns?: unknown;
  };
  const dataTableId =
    typeof obj.data_table_id === "string" && obj.data_table_id.length > 0
      ? obj.data_table_id
      : null;
  const rowIds = Array.isArray(obj.row_ids)
    ? obj.row_ids.filter((v): v is string => typeof v === "string")
    : null;
  return {
    data_table_id: dataTableId,
    row_ids: rowIds,
    view_mode: obj.view_mode === "server_backed" ? "server_backed" : null,
    total_rows:
      typeof obj.total_rows === "number" && obj.total_rows >= 0
        ? obj.total_rows
        : null,
    columns: Array.isArray(obj.columns)
      ? obj.columns.filter((v): v is string => typeof v === "string")
      : null,
  };
}
