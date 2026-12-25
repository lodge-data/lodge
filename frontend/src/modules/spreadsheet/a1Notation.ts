/** Spreadsheet A1 names for zero-based grid positions. */

/** Column letters for a zero-based index: 0 -> A, 26 -> AA. */
export function columnLetters(column: number): string {
  let value = column + 1;
  let label = "";
  while (value > 0) {
    const remainder = (value - 1) % 26;
    label = String.fromCharCode(65 + remainder) + label;
    value = Math.floor((value - 1) / 26);
  }
  return label;
}

/** A cell's A1 address for a zero-based row and column: (86, 16) -> Q87. */
export function cellRef(row: number, column: number): string {
  return `${columnLetters(column)}${row + 1}`;
}

/** The column letters of an A1 address: "AB12" -> "AB". Null when it is not one. */
export function addressColumn(address: string | null | undefined): string | null {
  const match = address ? /^([A-Z]+)\d+$/.exec(address) : null;
  return match ? match[1] : null;
}
