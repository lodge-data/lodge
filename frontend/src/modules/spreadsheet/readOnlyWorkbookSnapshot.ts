import { defineSourceText } from "@/lib/i18n";
export type WorkbookCellValue = string | number | boolean | null | undefined;

export function rowsToReadOnlyWorkbookSnapshot(
  title: string,
  columns: string[],
  rows: Array<Record<string, unknown>>,
): Record<string, unknown> | null {
  if (columns.length === 0 && rows.length === 0) return null;
  const sheetId = "sheet1";
  const cellData: Record<
    string,
    Record<string, { v: string | number | boolean }>
  > = {};
  columns.forEach((column, columnIndex) => {
    cellData["0"] ??= {};
    cellData["0"][String(columnIndex)] = { v: column };
  });
  rows.forEach((row, rowIndex) => {
    const sheetRow = String(rowIndex + 1);
    cellData[sheetRow] = {};
    columns.forEach((column, columnIndex) => {
      cellData[sheetRow][String(columnIndex)] = {
        v: formatWorkbookValue(row[column]),
      };
    });
  });
  return {
    id: `read-only-preview-${sheetId}`,
    name: title || defineSourceText("Preview"),
    sheetOrder: [sheetId],
    sheets: {
      [sheetId]: {
        id: sheetId,
        name: title || defineSourceText("Preview"),
        rowCount: Math.max(1, rows.length + 1),
        columnCount: Math.max(26, columns.length),
        cellData,
      },
    },
  };
}

export function formatWorkbookValue(
  value: unknown,
): string | number | boolean {
  if (value === null || value === undefined) return "";
  // Numbers and booleans are preserved natively so the spreadsheet
  // engine right-aligns and formats them as values, not text.
  if (
    typeof value === "string" ||
    typeof value === "number" ||
    typeof value === "boolean"
  ) {
    return value;
  }
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}
