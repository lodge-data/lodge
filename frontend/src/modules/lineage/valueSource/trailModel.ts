import { lineageNodeKey } from "../lineageFolding";
import type { RowOrigin, RowOriginCell, RowOriginSourceRow, RowSelector } from "./rowOriginApi";
import { rowSelectorKey } from "./rowOriginApi";
import type { ValueSource } from "./valueSourceModel";

/** A row read, being read, or that could not be read. */
export type HopLoad =
  | { status: "loading" }
  | { status: "ready"; data: RowOrigin }
  | { status: "error"; message: string; missing: boolean };

/** A row on a trail, and what it is known to hold. */
export interface TrailHop {
  key: string;
  selector: RowSelector;
  load: HopLoad;
}

/** Why a trail stops where it does. */
export type TrailEnd =
  | { kind: "sheet" }
  | { kind: "loading" }
  | { kind: "error"; message: string; missing: boolean; tableId: string }
  | { kind: "not_found" }
  | { kind: "untraced"; reason: string | null }
  | { kind: "not_recorded" }
  | { kind: "no_named_rows"; unnamed: number; withheld: number }
  | { kind: "folded"; hopKey: string; count: number }
  | { kind: "more"; hopKey: string; remaining: number }
  | { kind: "cycle" }
  | { kind: "too_deep" };

/** One path from the value's row back to where it starts, value's row first. */
export interface TrailPath {
  key: string;
  hops: TrailHop[];
  end: TrailEnd;
}

/** A row whose sources are this many or fewer shows each of them at once;
 *  more fold into one "+N rows" step the reader opens. */
export const AUTO_OPEN_SOURCES = 3;
/** Rows a trail walks through at most. Transforms rarely chain this deep; a
 *  longer chain says where it stopped. */
export const MAX_TRAIL_DEPTH = 24;

export interface TrailState {
  /** Each row read so far, by selector key. */
  loads: ReadonlyMap<string, HopLoad>;
  /** Input rows read in later pages, by the key of the row they feed. */
  morePages: ReadonlyMap<string, readonly RowOriginSourceRow[]>;
  /** Rows the reader opened past the automatic limit. */
  opened: ReadonlySet<string>;
}

export function selectorOf(row: RowOriginSourceRow): RowSelector {
  return { tableId: row.table_id, rowId: row.row_id, transactionId: row.transaction_id };
}

function sourceRows(origin: RowOrigin, key: string, state: TrailState): RowOriginSourceRow[] {
  return [...(origin.sources?.rows ?? []), ...(state.morePages.get(key) ?? [])];
}

/**
 * Every path from the roots back to where each value starts, and the rows
 * still to read to draw them. A row with few sources opens each one; a row
 * with more stops in a step the reader opens.
 */
export function buildTrails(
  roots: readonly RowSelector[],
  state: TrailState,
): { paths: TrailPath[]; toRead: RowSelector[] } {
  const paths: TrailPath[] = [];
  const toRead = new Map<string, RowSelector>();

  const walk = (selector: RowSelector, before: TrailHop[], pathKey: string) => {
    const key = rowSelectorKey(selector);
    const load = state.loads.get(key);
    if (!load) toRead.set(key, selector);
    const hop: TrailHop = { key, selector, load: load ?? { status: "loading" } };
    const hops = [...before, hop];
    const finish = (end: TrailEnd) => paths.push({ key: `${pathKey}>${key}`, hops, end });
    if (before.some((earlier) => earlier.key === key)) return finish({ kind: "cycle" });
    if (hop.load.status === "loading") return finish({ kind: "loading" });
    if (hop.load.status === "error") {
      return finish({
        kind: "error",
        message: hop.load.message,
        missing: hop.load.missing,
        tableId: selector.tableId,
      });
    }
    const origin = hop.load.data;
    if (!origin.found || !origin.row) return finish({ kind: "not_found" });
    if (origin.sheet) return finish({ kind: "sheet" });
    const sources = origin.sources;
    if (!sources || sources.status === "not_recorded") return finish({ kind: "not_recorded" });
    if (sources.status === "untraced") return finish({ kind: "untraced", reason: sources.reason });
    const rows = sourceRows(origin, key, state);
    if (rows.length === 0) {
      return finish({
        kind: "no_named_rows",
        unnamed: sources.unnamed,
        withheld: sources.withheld,
      });
    }
    if (hops.length >= MAX_TRAIL_DEPTH) return finish({ kind: "too_deep" });
    if (rows.length > AUTO_OPEN_SOURCES && !state.opened.has(key)) {
      return finish({ kind: "folded", hopKey: key, count: sources.listed - sources.withheld });
    }
    for (const row of rows) walk(selectorOf(row), hops, `${pathKey}>${key}`);
    const remaining = sources.listed - sources.withheld - rows.length;
    if (remaining > 0) {
      paths.push({ key: `${pathKey}>${key}>more`, hops, end: { kind: "more", hopKey: key, remaining } });
    }
  };

  roots.forEach((root, index) => walk(root, [], String(index)));
  return { paths, toRead: [...toRead.values()] };
}

function comparable(value: unknown): string | null {
  if (value === null || value === undefined) return null;
  if (typeof value === "object") return null;
  const text = String(value).trim().toLowerCase();
  return text ? text : null;
}

/** The text of each cell a value was written from, to find it again upstream. */
export function valueTexts(cells: readonly RowOriginCell[], columns: readonly string[]): Set<string> {
  const wanted = new Set(columns.map((column) => column.toLowerCase()));
  const texts = new Set<string>();
  for (const cell of cells) {
    if (!wanted.has(cell.column.toLowerCase())) continue;
    const text = comparable(cell.value);
    if (text) texts.add(text);
  }
  return texts;
}

/** The cells of a row that hold the value. */
export function matchingCells(
  cells: readonly RowOriginCell[],
  texts: ReadonlySet<string>,
): RowOriginCell[] {
  if (texts.size === 0) return [];
  return cells.filter((cell) => {
    const text = comparable(cell.value);
    return text !== null && texts.has(text);
  });
}

/** Whether a trail's spreadsheet row holds a cell with the value itself. */
function reachesValueCell(path: TrailPath, columns: readonly string[]): boolean {
  const first = path.hops[0];
  const last = path.hops[path.hops.length - 1];
  if (path.end.kind !== "sheet" || first?.load.status !== "ready" || last?.load.status !== "ready") {
    return false;
  }
  const texts = valueTexts(first.load.data.row?.cells ?? [], columns);
  return matchingCells(last.load.data.row?.cells ?? [], texts).length > 0;
}

/** Trails that end on the value's own cell first, every other trail after, each in order. */
export function valueCellFirst(paths: readonly TrailPath[], columns: readonly string[]): TrailPath[] {
  const reaching = paths.filter((path) => reachesValueCell(path, columns));
  return [...reaching, ...paths.filter((path) => !reaching.includes(path))];
}

/** The spreadsheet link for a whole row, when its tab is known. */
export function sheetRowUrl(tabUrl: string | null, row: number | null): string | null {
  return tabUrl && row ? `${tabUrl}&range=${row}:${row}` : null;
}

/** Every asset a trail passes through, as lineage node keys. */
export function trailAssetKeys(paths: readonly TrailPath[]): Set<string> {
  const keys = new Set<string>();
  for (const path of paths) {
    for (const hop of path.hops) {
      keys.add(lineageNodeKey("datatable", hop.selector.tableId));
      if (hop.load.status !== "ready") continue;
      const { producer, sheet } = hop.load.data;
      if (producer?.id && (producer.kind === "transform" || producer.kind === "connector")) {
        keys.add(lineageNodeKey(producer.kind, producer.id));
      }
      if (sheet?.connector) keys.add(lineageNodeKey("connector", sheet.connector.id));
    }
  }
  return keys;
}

/** The table rows a value was written from, as trail roots. */
export function trailRoots(sources: readonly ValueSource[]): RowSelector[] {
  return sources.flatMap((source) =>
    source.kind === "datatable" && source.rowKey
      ? [{ tableId: source.id, rowKey: source.rowKey, transactionId: source.transactionId }]
      : [],
  );
}
