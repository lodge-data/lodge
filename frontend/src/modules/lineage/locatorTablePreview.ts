import { apiFetch } from "@/api/client";
import type { SpreadsheetPresenceSelection } from "@/modules/spreadsheet/useSpreadsheetPresence";
import { formatLocatorBreadcrumb } from "@/modules/workspace/assetLocators";
import type { LocatorEmbedState } from "./locatorEmbedTypes";
import { defineSourceText, sourceText, defineText } from "@/lib/i18n";
import {
  dataTablePreviewForLocator,
  type DataTableLocatorPreview,
  type DataTablePreviewResponse,
} from "./provenancePreviews";

export async function loadDataTableAssetPreview(
  assetId: string,
  locator: Record<string, unknown> | null,
): Promise<LocatorEmbedState> {
  const wholeParams = new URLSearchParams();
  wholeParams.set("limit", "100");
  const wholePreview = await apiFetch<DataTablePreviewResponse>(
    `/tables/${assetId}/preview?${wholeParams.toString()}`,
  );
  const wholeTable = dataTablePreviewForLocator(wholePreview, null);
  if (!wholeTable) {
    return {
      status: "ready",
      title: wholePreview.table,
      subtitle: formatLocatorBreadcrumb("datatable", locator) ?? undefined,
      message: defineText(
        "No readable table preview is available for this asset.",
      ),
    };
  }
  const focusedTable = locator
    ? await loadFocusedDataTableRows(assetId, locator)
    : null;
  const merged = mergeFocusedRowsIntoWholeTable(wholeTable, focusedTable);
  const workbookPreview = datatableWorkbookPreview(
    assetId,
    wholePreview.table,
    merged.columns,
    merged.rows,
  );
  return {
    status: "ready",
    title: wholePreview.table,
    subtitle: sourceText(focusedTable?.label ?? wholeTable.label),
    spreadsheet: {
      workspaceId: `datatable-preview-${assetId}`,
      stateJson: workbookPreview.stateJson,
      selection: workbookPreview.selection,
    },
  };
}

function datatableWorkbookPreview(
  assetId: string,
  tableName: string,
  columns: string[],
  rows: { key: string; values: string[]; highlighted?: boolean }[],
): {
  stateJson: Record<string, unknown>;
  selection: SpreadsheetPresenceSelection | null;
} {
  const sheetId = "sheet1";
  const cellData: Record<string, Record<string, { v: string }>> = {};
  columns.forEach((column, columnIndex) => {
    cellData["0"] ??= {};
    cellData["0"][String(columnIndex)] = { v: column };
  });
  rows.forEach((row, rowIndex) => {
    const sheetRow = String(rowIndex + 1);
    cellData[sheetRow] = {};
    row.values.forEach((value, columnIndex) => {
      cellData[sheetRow][String(columnIndex)] = { v: value };
    });
  });
  const highlightedIndex = rows.findIndex((row) => row.highlighted);
  return {
    stateJson: {
      id: `datatable-preview-${assetId}`,
      name: tableName,
      sheetOrder: [sheetId],
      sheets: {
        [sheetId]: {
          id: sheetId,
          name: tableName || defineSourceText("DataTable"),
          rowCount: Math.max(100, rows.length + 1),
          columnCount: Math.max(26, columns.length),
          cellData,
        },
      },
      custom: {
        lodge: {
          data_table_id: assetId,
          row_ids: rows.map((row) => row.key),
        },
      },
    },
    selection:
      highlightedIndex >= 0
        ? {
            sheetId,
            startRow: highlightedIndex + 1,
            endRow: highlightedIndex + 1,
            startColumn: 0,
            endColumn: Math.max(0, columns.length - 1),
          }
        : null,
  };
}

async function loadFocusedDataTableRows(
  assetId: string,
  locator: Record<string, unknown>,
): Promise<DataTableLocatorPreview | null> {
  const params = new URLSearchParams();
  params.set("limit", "20");
  params.set("locator", JSON.stringify(locator));
  const preview = await apiFetch<DataTablePreviewResponse>(
    `/tables/${assetId}/preview?${params.toString()}`,
  );
  return dataTablePreviewForLocator(preview, locator);
}

function mergeFocusedRowsIntoWholeTable(
  wholeTable: DataTableLocatorPreview,
  focusedTable: DataTableLocatorPreview | null,
): {
  columns: string[];
  rows: { key: string; values: string[]; highlighted?: boolean }[];
} {
  if (!focusedTable || focusedTable.rows.length === 0) {
    return {
      columns: wholeTable.columns,
      rows: wholeTable.rows.map((row) => ({ ...row, highlighted: false })),
    };
  }
  const columns = mergeColumns(wholeTable.columns, focusedTable.columns);
  const focusedKeys = new Set(focusedTable.rows.map((row) => row.key));
  const focusedSignatures = new Set(
    focusedTable.rows.map((row) =>
      rowSignature(remapRow(row, focusedTable.columns, columns)),
    ),
  );
  const wholeRows = wholeTable.rows.map((row) => {
    const remapped = remapRow(row, wholeTable.columns, columns);
    return {
      ...remapped,
      highlighted:
        focusedKeys.has(row.key) ||
        focusedSignatures.has(rowSignature(remapped)),
    };
  });
  return { columns, rows: wholeRows };
}

function mergeColumns(left: string[], right: string[]): string[] {
  const seen = new Set<string>();
  const out: string[] = [];
  for (const column of [...left, ...right]) {
    if (seen.has(column)) continue;
    seen.add(column);
    out.push(column);
  }
  return out;
}

function remapRow(
  row: { key: string; values: string[] },
  fromColumns: string[],
  toColumns: string[],
): { key: string; values: string[] } {
  return {
    key: row.key,
    values: toColumns.map((column) => {
      const index = fromColumns.indexOf(column);
      return index >= 0 ? (row.values[index] ?? "") : "";
    }),
  };
}

function rowSignature(row: { values: string[] }): string {
  return JSON.stringify(row.values);
}
