type RecordValue = Record<string, unknown>;
const MIN_COLUMN_WIDTH = 96;
const MAX_COLUMN_WIDTH = 480;
const CELL_PADDING = 20;
/** Text needing more lines than this stays on one clipped line, so a single
 *  long value (a route, a JSON body) cannot push the other rows off screen. */
const MAX_WRAPPED_LINES = 8;
const CLIP = 2;
const WRAP = 3;

/** Fill missing dimensions without overriding imported or manually saved sizes. */
export function sizeSheetToContent(
  sheet: RecordValue,
  styles: RecordValue = {},
): RecordValue {
  const cells = record(sheet.cellData);
  const columnData = { ...record(sheet.columnData) };
  const rowData = { ...record(sheet.rowData) };
  const widths = new Map<string, number>();
  const context =
    typeof document === "undefined"
      ? null
      : document.createElement("canvas").getContext("2d");
  const measure = (text: string, style: RecordValue) => {
    const size = typeof style.fs === "number" ? style.fs : 11;
    if (!context) return Array.from(text).length * size * 0.75;
    context.font = `${style.bl === 1 ? "bold " : ""}${size}pt ${typeof style.ff === "string" ? style.ff : "Arial"}`;
    return context.measureText(text).width;
  };
  const cellStyle = (cell: RecordValue) =>
    typeof cell.s === "string" ? record(styles[cell.s]) : record(cell.s);
  for (const row of Object.values(cells)) {
    for (const [column, raw] of Object.entries(record(row))) {
      if (typeof record(columnData[column]).w === "number") continue;
      const cell = record(raw);
      const text = cellText(cell);
      if (!text) continue;
      const style = cellStyle(cell);
      const width =
        text
          .split(/\r?\n/)
          .reduce((width, line) => Math.max(width, measure(line, style)), 0) +
        CELL_PADDING;
      widths.set(
        column,
        Math.min(
          MAX_COLUMN_WIDTH,
          Math.max(widths.get(column) ?? MIN_COLUMN_WIDTH, width),
        ),
      );
    }
  }
  if (widths.size === 0) return sheet;
  for (const [column, width] of widths) {
    columnData[column] = { ...record(columnData[column]), w: Math.ceil(width) };
  }
  const cellData = { ...cells };
  for (const [rowKey, rawRow] of Object.entries(cells)) {
    let rowHeight = 0;
    const row = { ...record(rawRow) };
    for (const [column, raw] of Object.entries(row)) {
      const width = widths.get(column);
      if (width === undefined) continue;
      const cell = record(raw);
      const text = cellText(cell);
      const style = cellStyle(cell);
      // Explicit clipping, wrapping, rotations and rich text retain their authored layout.
      if (!text || style.tb !== undefined || style.tr !== undefined || cell.p)
        continue;
      const lines = wrappedLineCount(text, width - CELL_PADDING, (line) =>
        measure(line, style),
      );
      if (lines <= 1) continue;
      const fits = lines <= MAX_WRAPPED_LINES;
      row[column] = { ...cell, s: { ...style, tb: fits ? WRAP : CLIP } };
      if (!fits) continue;
      rowHeight = Math.max(
        rowHeight,
        lines * (typeof style.fs === "number" ? style.fs : 11) * 1.8 + 6,
      );
    }
    cellData[rowKey] = row;
    if (rowHeight && typeof record(rowData[rowKey]).h !== "number") {
      rowData[rowKey] = { ...record(rowData[rowKey]), h: Math.ceil(rowHeight) };
    }
  }
  return { ...sheet, columnData, rowData, cellData };
}

function cellText(cell: RecordValue): string {
  return typeof cell.v === "string" ||
    typeof cell.v === "number" ||
    typeof cell.v === "boolean"
    ? String(cell.v)
    : "";
}

function record(value: unknown): RecordValue {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as RecordValue)
    : {};
}

/** Lines ``text`` wraps to. Stops counting once past ``MAX_WRAPPED_LINES``. */
function wrappedLineCount(
  text: string,
  width: number,
  measure: (text: string) => number,
): number {
  let count = 0;
  for (const line of text.split(/\r?\n/)) {
    count += 1;
    let current = "";
    for (const word of line.match(/\S+\s*|\s+/gu) ?? []) {
      if (measure(current + word) <= width) {
        current += word;
        continue;
      }
      if (current) {
        count += 1;
        current = "";
      }
      for (const character of word.trimStart()) {
        if (current && measure(current + character) > width) {
          count += 1;
          if (count > MAX_WRAPPED_LINES) return count;
          current = "";
        }
        current += character;
      }
    }
    if (count > MAX_WRAPPED_LINES) return count;
  }
  return count;
}
