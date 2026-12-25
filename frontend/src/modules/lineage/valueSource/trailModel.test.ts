import { describe, expect, it } from "vitest";
import { rowSelectorKey, type RowOrigin, type RowSelector } from "./rowOriginApi";
import {
  buildTrails,
  matchingCells,
  valueCellFirst,
  valueTexts,
  type HopLoad,
  type TrailState,
} from "./trailModel";

const root: RowSelector = { tableId: "master", rowKey: "k", transactionId: "tx-m" };

function origin(table: string, sources: Partial<NonNullable<RowOrigin["sources"]>> | null, extra: Partial<RowOrigin> = {}): RowOrigin {
  return {
    table: { id: table, name: table },
    transaction_id: `tx-${table}`,
    found: true,
    producer: { kind: "transform", id: "t", name: "Step", language: "sql" },
    row: { number: 1, row_id: `${table}-row`, matching_rows: 1, cells: [] },
    sheet: null,
    sources: sources && {
      status: "recorded",
      reason: null,
      total: 0,
      listed: 0,
      withheld: 0,
      unnamed: 0,
      rows: [],
      next_offset: null,
      inputs: [],
      ...sources,
    },
    ...extra,
  };
}

function inputRows(count: number) {
  return Array.from({ length: count }, (_, index) => ({
    table_id: "synced",
    table_name: "Synced",
    transaction_id: "tx-s",
    row_id: `r${index}`,
  }));
}

function state(loads: [RowSelector, RowOrigin][], extra: Partial<TrailState> = {}): TrailState {
  return {
    loads: new Map<string, HopLoad>(
      loads.map(([selector, data]) => [rowSelectorKey(selector), { status: "ready", data }]),
    ),
    morePages: new Map(),
    opened: new Set(),
    ...extra,
  };
}

const sheet = {
  connector: null,
  file_id: "f",
  file_name: "Book",
  tab: "Tab",
  tab_id: 1,
  row: 4,
  first_column: 1,
  file_url: null,
  tab_url: null,
  position_recorded: true,
};

describe("buildTrails", () => {
  it("reads the root first and walks each source row to its sheet", () => {
    expect(buildTrails([root], state([])).toRead).toEqual([root]);
    const rows = inputRows(2);
    const loaded = state([
      [root, origin("master", { total: 2, listed: 2, rows })],
      [{ tableId: "synced", rowId: "r0", transactionId: "tx-s" }, origin("synced", null, { sheet })],
    ]);
    const { paths, toRead } = buildTrails([root], loaded);
    expect(paths.map((path) => path.end.kind)).toEqual(["sheet", "loading"]);
    expect(toRead).toEqual([{ tableId: "synced", rowId: "r1", transactionId: "tx-s" }]);
  });

  it("folds many source rows until the reader opens them", () => {
    const rows = inputRows(5);
    const loaded = state([[root, origin("master", { total: 5, listed: 5, rows })]]);
    const folded = buildTrails([root], loaded).paths;
    expect(folded.map((path) => path.end)).toEqual([
      { kind: "folded", hopKey: rowSelectorKey(root), count: 5 },
    ]);
    const opened = buildTrails([root], { ...loaded, opened: new Set([rowSelectorKey(root)]) });
    expect(opened.paths).toHaveLength(5);
    expect(opened.toRead).toHaveLength(5);
  });

  it("offers the next page when more source rows are listed than read", () => {
    const loaded = state([[root, origin("master", { total: 60, listed: 60, rows: inputRows(2), next_offset: 2 })]]);
    const ends = buildTrails([root], loaded).paths.map((path) => path.end);
    expect(ends).toContainEqual({ kind: "more", hopKey: rowSelectorKey(root), remaining: 58 });
  });

  it("says why a trail stops", () => {
    const untraced = state([[root, origin("master", { status: "untraced", reason: "python" })]]);
    expect(buildTrails([root], untraced).paths[0]?.end).toEqual({ kind: "untraced", reason: "python" });
    const missing = state([[root, origin("master", null, { found: false, row: null })]]);
    expect(buildTrails([root], missing).paths[0]?.end).toEqual({ kind: "not_found" });
    const loop = state([
      [root, origin("master", { total: 1, listed: 1, rows: [{ table_id: "master", table_name: "m", transaction_id: "tx-m", row_id: "k" }] })],
      [{ tableId: "master", rowId: "k", transactionId: "tx-m" }, origin("master", { total: 1, listed: 1, rows: [{ table_id: "master", table_name: "m", transaction_id: "tx-m", row_id: "k" }] })],
    ]);
    expect(buildTrails([root], loop).paths[0]?.end).toEqual({ kind: "cycle" });
  });
});

describe("value cells", () => {
  it("finds the value's cells again by their text", () => {
    const texts = valueTexts([{ column: "Due", value: "2025-08-15" }, { column: "name", value: "x" }], ["due"]);
    const cells = [
      { column: "due_date", value: " 2025-08-15 " },
      { column: "other", value: "2025-08-16" },
    ];
    expect(matchingCells(cells, texts)).toEqual([cells[0]]);
  });

  it("puts the trail that ends on the value's own cell first", () => {
    const due = { column: "due", value: "2025-08-15" };
    const name = { column: "name", value: "Soren Halvik" };
    const rows = [
      { table_id: "roster", table_name: "Roster", transaction_id: "tx-r", row_id: "r62" },
      { table_id: "plan", table_name: "Plan", transaction_id: "tx-p", row_id: "p5" },
    ];
    const withCells = (data: RowOrigin, cells: { column: string; value: string }[]): RowOrigin => ({
      ...data,
      row: { number: 1, row_id: "x", matching_rows: 1, cells },
    });
    const loaded = state([
      [root, withCells(origin("master", { total: 2, listed: 2, rows }), [name, due])],
      [{ tableId: "roster", rowId: "r62", transactionId: "tx-r" }, withCells(origin("roster", null, { sheet }), [name])],
      [{ tableId: "plan", rowId: "p5", transactionId: "tx-p" }, withCells(origin("plan", null, { sheet }), [due])],
    ]);
    const { paths } = buildTrails([root], loaded);
    expect(paths.map((path) => path.hops.at(-1)?.selector.tableId)).toEqual(["roster", "plan"]);

    const ordered = valueCellFirst(paths, ["due"]);

    expect(ordered.map((path) => path.hops.at(-1)?.selector.tableId)).toEqual(["plan", "roster"]);
  });
});
