import { useEffect, useState, type MutableRefObject } from "react";
import { apiFetch } from "@/api/client";
import { defineSourceText } from "@/lib/i18n";
import { useLocatorTarget } from "@/modules/lineage/useLocatorTarget";
import { spreadsheetSelectionFromLocator } from "./spreadsheetLocatorSelection";
import { isPlainObject } from "./spreadsheetPrimitiveUtils";
import type { SpreadsheetPresenceSelection } from "./useSpreadsheetPresence";

interface SourceRowPosition {
  first_row_index: number | null;
  matching_rows: number;
  identity: Record<string, unknown>;
}

export function selectionFromSourceIdentity(
  snapshot: Record<string, unknown>,
  source: SourceRowPosition,
  serverBacked: boolean,
): SpreadsheetPresenceSelection | null {
  const sheets = isPlainObject(snapshot.sheets) ? snapshot.sheets : {};
  const [sheetId, sheet] = Object.entries(sheets)[0] ?? [];
  if (!sheetId || !isPlainObject(sheet)) return null;
  const cells = isPlainObject(sheet.cellData) ? sheet.cellData : {};
  const header = isPlainObject(cells["0"]) ? cells["0"] : {};
  let row = source.first_row_index === null ? null : source.first_row_index + 1;
  if (!serverBacked) {
    const columns = Object.entries(source.identity).map(([name, value]) => ({
      column: Object.keys(header).find(
        (key) => cellValue(header[key]) === name,
      ),
      value,
    }));
    if (!columns.length || columns.some(({ column }) => column === undefined))
      return null;
    row =
      Object.keys(cells)
        .map(Number)
        .filter((index) => index > 0)
        .sort((a, b) => a - b)
        .find((index) => {
          const record = cells[String(index)];
          return (
            isPlainObject(record) &&
            columns.every(({ column, value }) => {
              const actual = cellValue(record[column!]);
              return value == null
                ? actual == null || actual === ""
                : actual != null && String(actual) === String(value);
            })
          );
        }) ?? null;
  }
  if (row === null || row < 1 || !Number.isSafeInteger(row)) return null;
  if (typeof sheet.rowCount === "number" && row >= sheet.rowCount) return null;
  return {
    sheetId,
    startRow: row,
    endRow: row,
    startColumn: 0,
    endColumn: Math.max(
      0,
      ...Object.keys(header).map(Number).filter(Number.isSafeInteger),
    ),
  };
}

function cellValue(cell: unknown): unknown {
  return isPlainObject(cell) ? cell.v : null;
}

interface NavigationOptions {
  tableId: string | null;
  serverBacked: boolean;
  ready: boolean;
  workbookKey: string;
  snapshotRef: MutableRefObject<(() => Record<string, unknown>) | null>;
  jumpRef: MutableRefObject<
    ((selection: SpreadsheetPresenceSelection) => void) | null
  >;
}

export function useSpreadsheetSourceNavigation({
  tableId,
  serverBacked,
  ready,
  workbookKey,
  snapshotRef,
  jumpRef,
}: NavigationOptions): string | null {
  const spreadsheetLocator = useLocatorTarget("spreadsheet_workspace");
  const tableLocator = useLocatorTarget("datatable");
  const [notice, setNotice] = useState<string | null>(null);
  useEffect(() => {
    const locator = spreadsheetLocator ?? tableLocator;
    setNotice(null);
    if (!ready || !locator) return;
    const snapshot = snapshotRef.current?.();
    if (!snapshot) return;
    const sheet = isPlainObject(snapshot.sheets)
      ? Object.values(snapshot.sheets)[0]
      : null;
    const columnCount =
      isPlainObject(sheet) && typeof sheet.columnCount === "number"
        ? sheet.columnCount
        : null;
    const selection = spreadsheetSelectionFromLocator(
      snapshot,
      spreadsheetLocator ? "spreadsheet_workspace" : "datatable",
      locator,
      columnCount,
    );
    if (selection) {
      jumpRef.current?.(selection);
      return;
    }
    const rowKey = typeof locator.row_key === "string" ? locator.row_key : null;
    if (!tableId || !rowKey) return;
    let cancelled = false;
    setNotice(defineSourceText("Locating source row…"));
    apiFetch<SourceRowPosition>(
      `/tables/${tableId}/source-row?row_key=${encodeURIComponent(rowKey)}`,
    )
      .then((source) => {
        if (cancelled) return;
        const current = snapshotRef.current?.();
        const target = current
          ? selectionFromSourceIdentity(current, source, serverBacked)
          : null;
        if (!target) {
          setNotice(
            defineSourceText(
              "The cited row is not available in this spreadsheet.",
            ),
          );
          return;
        }
        jumpRef.current?.(target);
        setNotice(
          source.matching_rows > 1
            ? defineSourceText("Showing the first matching source row.")
            : null,
        );
      })
      .catch(() => {
        if (!cancelled)
          setNotice(
            defineSourceText(
              "Could not locate the cited row. Reload to retry.",
            ),
          );
      });
    return () => {
      cancelled = true;
    };
  }, [
    spreadsheetLocator,
    tableLocator,
    tableId,
    serverBacked,
    ready,
    workbookKey,
    snapshotRef,
    jumpRef,
  ]);
  return notice;
}
