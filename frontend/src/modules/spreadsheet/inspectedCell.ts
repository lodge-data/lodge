/** Reading one cell of a read-only grid for the cell inspector. */

import { cellRef } from "./a1Notation";

/** The cell a read-only grid has selected, with its full value as text. */
export interface InspectedCell {
  row: number;
  columnIndex: number;
  /** Spreadsheet address, such as Q87. */
  address: string;
  /** The column's header text when the sheet has a header row. */
  column: string | null;
  value: string;
}

const text = (value: unknown) =>
  value === null || value === undefined ? "" : String(value);

interface CellReader {
  getRange: (row: number, column: number) => { getValue: () => unknown };
}

export function readCell(
  sheet: CellReader,
  row: number,
  column: number,
  headerRow: boolean,
): InspectedCell {
  return {
    row,
    columnIndex: column,
    address: cellRef(row, column),
    column:
      headerRow && row > 0
        ? text(sheet.getRange(0, column).getValue()) || null
        : null,
    value: text(sheet.getRange(row, column).getValue()),
  };
}
