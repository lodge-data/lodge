import { formatWorkbookValue } from "@/modules/spreadsheet/readOnlyWorkbookSnapshot";
import type { TableRowsPreviewPage } from "./useTableRowsPreview";

/** Format a preview page with its stable source row keys. */
export function tableRowsPreviewGridRows(
  page: TableRowsPreviewPage,
): { key: string; values: string[] }[] {
  return page.rows.map((row, index) => ({
    key: String(row.__lodge_preview_row_key ?? row.id ?? index),
    values: page.columns.map((column) => {
      const formatted = formatWorkbookValue(row[column]);
      return formatted === "" || formatted === null || formatted === undefined
        ? ""
        : String(formatted);
    }),
  }));
}
