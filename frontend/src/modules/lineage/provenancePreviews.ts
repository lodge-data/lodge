import { splitDocumentWorkspaceParagraphs } from "@/modules/document-workspaces/documentWorkspaceLocations";
import { defineSourceText } from "@/lib/i18n";
import type { LocalizedText } from "@/lib/i18n";

export interface DocumentLocatorPreview {
  label: LocalizedText;
  text: string;
}

export interface SpreadsheetLocatorPreview {
  label: LocalizedText;
  columns: string[];
  rows: { address: string; values: string[] }[];
}

export interface DataTablePreviewResponse {
  table: string;
  columns: string[];
  rows: Record<string, unknown>[];
  total_rows: number;
  source?: string;
  transaction_id?: string | null;
}

const PREVIEW_ROW_KEY_COLUMN = "__lodge_preview_row_key";

export interface DataTableLocatorPreview {
  label: LocalizedText;
  columns: string[];
  rows: { key: string; values: string[] }[];
}

export function documentPreviewForLocator(
  text: string,
  locator: Record<string, unknown> | null,
): DocumentLocatorPreview | null {
  if (!locator) return null;
  const paragraphs = splitDocumentWorkspaceParagraphs(text);
  const paragraphId = locator.paragraph_id;
  if (typeof paragraphId === "number") {
    const paragraph = paragraphs.find((item) => item.index === paragraphId);
    return paragraph
      ? {
          label: defineSourceText("Paragraph {value0}", {
            value0: paragraph.index,
          }),
          text: paragraph.content,
        }
      : null;
  }
  const start = locator.start_offset;
  const end = locator.end_offset;
  if (typeof start === "number" && typeof end === "number" && end > start) {
    const excerpt = text.slice(Math.max(0, start), Math.min(text.length, end));
    return excerpt
      ? {
          label: defineSourceText("Characters {value0}-{value1}", {
            value0: start,
            value1: end,
          }),
          text: excerpt,
        }
      : null;
  }
  if (locator.workspace_path === "document") {
    const first = paragraphs[0];
    return first
      ? { label: defineSourceText("Document"), text: first.content }
      : null;
  }
  return null;
}

export function spreadsheetPreviewForLocator(
  snapshot: Record<string, unknown>,
  locator: Record<string, unknown> | null,
): SpreadsheetLocatorPreview | null {
  if (!locator) return null;
  const cells = cellsForLocator(snapshot, locator);
  if (cells.length === 0) return null;
  return {
    label: previewLabel(locator),
    columns: ["Cell", "Value"],
    rows: cells.slice(0, 25).map((cell) => ({
      address: cell.address,
      values: [cell.address, cell.value],
    })),
  };
}

export function dataTablePreviewForLocator(
  preview: DataTablePreviewResponse,
  locator: Record<string, unknown> | null,
): DataTableLocatorPreview | null {
  if (preview.rows.length === 0) return null;
  const columns = preview.columns.filter(isReadableDataTableColumn).slice(0, 8);
  if (columns.length === 0) return null;
  return {
    label: dataTablePreviewLabel(locator, preview.table),
    columns,
    rows: preview.rows.slice(0, 8).map((row, index) => ({
      key: rowKey(row, index),
      values: columns.map((column) => displayValue(row[column])),
    })),
  };
}

function isReadableDataTableColumn(column: string): boolean {
  if (column === PREVIEW_ROW_KEY_COLUMN) return false;
  const normalized = column
    .replace(/([a-z0-9])([A-Z])/g, "$1_$2")
    .toLowerCase();
  if (normalized.startsWith("__")) return false;
  if (
    normalized === "id" ||
    normalized === "row_id" ||
    normalized === "row_key" ||
    normalized === "identity" ||
    normalized === "provenance" ||
    normalized === "why" ||
    normalized === "source_transaction_id" ||
    normalized === "transaction_id" ||
    normalized === "datatable_id" ||
    normalized === "provenance_datatable_id" ||
    normalized === "mapping_id" ||
    normalized === "source_mapping_id" ||
    normalized === "asset_id" ||
    normalized === "project_id" ||
    normalized === "tenant_id"
  ) {
    return false;
  }
  return !(
    normalized.endsWith("_id") ||
    normalized.endsWith("_ids") ||
    normalized.endsWith("_uuid") ||
    normalized.endsWith("_hash") ||
    normalized.endsWith("_key")
  );
}

function cellsForLocator(
  snapshot: Record<string, unknown>,
  locator: Record<string, unknown>,
): { address: string; value: string }[] {
  const sheetEntries = matchingSheets(snapshot, locator);
  const requested = requestedCells(locator);
  const out: { address: string; value: string }[] = [];
  for (const [sheetId, sheet] of sheetEntries) {
    const sheetName = sheetNameFor(sheetId, sheet);
    const cellData = isRecord(sheet.cellData) ? sheet.cellData : {};
    for (const [rowKey, rowValue] of Object.entries(cellData)) {
      if (!isRecord(rowValue)) continue;
      const row = toInt(rowKey);
      if (row === null) continue;
      for (const [columnKey, rawCell] of Object.entries(rowValue)) {
        const column = toInt(columnKey);
        if (column === null) continue;
        const address = cellRef(row, column);
        if (requested && !requested.has(address)) continue;
        const range = typeof locator.range === "string" ? locator.range : null;
        if (range && !cellInRange(address, range)) continue;
        out.push({
          address: `${sheetName}!${address}`,
          value: cellDisplayValue(rawCell),
        });
      }
    }
  }
  return out.sort((a, b) => a.address.localeCompare(b.address));
}

function matchingSheets(
  snapshot: Record<string, unknown>,
  locator: Record<string, unknown>,
): [string, Record<string, unknown>][] {
  const sheets = isRecord(snapshot.sheets) ? snapshot.sheets : {};
  const wanted = typeof locator.sheet === "string" ? locator.sheet : null;
  return Object.entries(sheets).filter(
    (entry): entry is [string, Record<string, unknown>] => {
      const [id, sheet] = entry;
      if (!isRecord(sheet)) return false;
      return !wanted || id === wanted || sheet.name === wanted;
    },
  );
}

function requestedCells(locator: Record<string, unknown>): Set<string> | null {
  const cells = locator.cell_addresses;
  if (!Array.isArray(cells)) return null;
  const valid = cells.filter(
    (cell): cell is string => typeof cell === "string",
  );
  return valid.length > 0 ? new Set(valid) : null;
}

function previewLabel(locator: Record<string, unknown>): string {
  if (typeof locator.range === "string") return locator.range;
  const cells = locator.cell_addresses;
  if (
    Array.isArray(cells) &&
    cells.length === 1 &&
    typeof cells[0] === "string"
  ) {
    return cells[0];
  }
  if (typeof locator.sheet === "string") return locator.sheet;
  return defineSourceText("Workbook");
}

function dataTablePreviewLabel(
  locator: Record<string, unknown> | null,
  tableName: string,
): string {
  if (!locator) return tableName;
  const cell = isRecord(locator.cell) ? locator.cell : null;
  const rowKeyValue =
    cell?.row_key ?? cell?.row_id ?? locator.row_key ?? locator.row_id;
  if (typeof rowKeyValue === "string" && rowKeyValue.length > 0) {
    return defineSourceText("Row {value0}", { value0: rowKeyValue.slice(0, 8) });
  }
  const rowIds = Array.isArray(locator.row_ids)
    ? locator.row_ids.filter(
        (value): value is number => typeof value === "number",
      )
    : [];
  if (rowIds.length === 1) return defineSourceText("Row {value0}", { value0: rowIds[0] });
  if (rowIds.length > 1) return defineSourceText("{value0} rows", { value0: rowIds.length });
  const rowRange = locator.row_range;
  if (
    Array.isArray(rowRange) &&
    rowRange.length === 2 &&
    typeof rowRange[0] === "number" &&
    typeof rowRange[1] === "number"
  ) {
    return defineSourceText("Rows {value0}-{value1}", { value0: rowRange[0], value1: rowRange[1] });
  }
  return tableName;
}

function rowKey(row: Record<string, unknown>, index: number): string {
  const id =
    row[PREVIEW_ROW_KEY_COLUMN] ?? row.id ?? row.ID ?? row.name ?? row.Name;
  return typeof id === "string" || typeof id === "number"
    ? String(id)
    : String(index);
}

function sheetNameFor(id: string, sheet: Record<string, unknown>): string {
  return typeof sheet.name === "string" ? sheet.name : id;
}

function cellDisplayValue(raw: unknown): string {
  if (isRecord(raw)) {
    const value = raw.v ?? raw.p ?? raw.f ?? "";
    return displayValue(value);
  }
  return displayValue(raw);
}

function displayValue(raw: unknown): string {
  if (raw == null) return "";
  if (
    typeof raw === "string" ||
    typeof raw === "number" ||
    typeof raw === "boolean"
  ) {
    return String(raw);
  }
  if (Array.isArray(raw)) {
    return defineSourceText("{count, plural, one {# item} other {# items}}", {
      count: raw.length,
    });
  }
  if (isRecord(raw)) {
    const keys = Object.keys(raw).slice(0, 3);
    return keys.length > 0 ? `Record with ${keys.join(", ")}` : "Record";
  }
  return String(raw);
}

function cellRef(row: number, column: number): string {
  let col = column + 1;
  let letters = "";
  while (col) {
    const rem = (col - 1) % 26;
    letters = String.fromCharCode(65 + rem) + letters;
    col = Math.floor((col - 1) / 26);
  }
  return `${letters}${row + 1}`;
}

function cellInRange(cell: string, range: string): boolean {
  const [rawStart, rawEnd] = range.split(":");
  if (!rawEnd) return cell === rawStart;
  const parsed = parseCell(cell);
  const start = parseCell(rawStart);
  const end = parseCell(rawEnd);
  if (!parsed || !start || !end) return false;
  return (
    parsed.row >= Math.min(start.row, end.row) &&
    parsed.row <= Math.max(start.row, end.row) &&
    parsed.column >= Math.min(start.column, end.column) &&
    parsed.column <= Math.max(start.column, end.column)
  );
}

function parseCell(cell: string): { row: number; column: number } | null {
  const match = /^([A-Z]{1,3})([1-9][0-9]{0,6})$/.exec(cell);
  if (!match) return null;
  let column = 0;
  for (const ch of match[1]) column = column * 26 + (ch.charCodeAt(0) - 64);
  return { row: Number(match[2]) - 1, column: column - 1 };
}

function toInt(value: unknown): number | null {
  const parsed = Number(value);
  return Number.isInteger(parsed) && parsed >= 0 ? parsed : null;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return value !== null && typeof value === "object" && !Array.isArray(value);
}
