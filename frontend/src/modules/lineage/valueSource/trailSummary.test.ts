import { describe, expect, it } from "vitest";
import type { RowOrigin } from "./rowOriginApi";
import type { TrailColumns } from "./trailColumns";
import type { TrailEnd, TrailHop, TrailPath } from "./trailModel";
import { sheetPlace, summarizeTrail } from "./trailSummary";

function hop(
  key: string,
  data: Partial<RowOrigin> | null,
): TrailHop {
  return {
    key,
    selector: { tableId: key, rowKey: "r", transactionId: "tx" },
    load: data
      ? { status: "ready", data: data as RowOrigin }
      : { status: "loading" },
  };
}

function path(end: TrailEnd, ...hops: TrailHop[]): TrailPath {
  return { key: "p", hops, end };
}

const transform = {
  kind: "transform",
  id: "t",
  name: "Master roster",
  language: "sql",
  last_run_at: null,
} as RowOrigin["producer"];
const connector = {
  kind: "connector",
  id: "c",
  name: "Roster drive",
  language: null,
  last_run_at: null,
} as RowOrigin["producer"];
const sheetRow = {
  producer: connector,
  row: {
    number: 5,
    row_id: "s-5",
    matching_rows: 1,
    cells: [
      { column: "name", value: "Maya", address: "A7" },
      { column: "height", value: 70, address: "B7" },
      { column: "notes", value: null },
    ],
  },
  sheet: { file_name: "Roster.xlsx", tab: "Team", row: 7 },
} as Partial<RowOrigin>;

describe("summarizeTrail", () => {
  it("names the focused cells and counts transforms but not syncs", () => {
    const focused = new Map<string, TrailColumns>([
      ["sheet", { names: ["height", "notes"], recorded: true }],
    ]);
    const summary = summarizeTrail(
      path(
        { kind: "sheet" },
        hop("master", { producer: transform }),
        hop("sheet", sheetRow),
      ),
      focused,
      new Set(),
    );
    expect(summary).toEqual({
      sheet: { fileName: "Roster.xlsx", row: 7, cells: ["B7"] },
      steps: 1,
    });
  });

  it("reports no sheet while the trail stops before one", () => {
    const summary = summarizeTrail(
      path(
        { kind: "untraced", reason: "python" },
        hop("master", { producer: transform }),
        hop("middle", null),
      ),
      new Map(),
      new Set(),
    );
    expect(summary).toEqual({ sheet: null, steps: 1 });
  });

  it("falls back to the value's text where column lineage is not recorded", () => {
    const summary = summarizeTrail(
      path({ kind: "sheet" }, hop("sheet", sheetRow)),
      new Map(),
      new Set(["maya"]),
    );
    expect(summary.sheet?.cells).toEqual(["A7"]);
  });

  it("keeps the sheet row when no cell holds the value", () => {
    const summary = summarizeTrail(
      path({ kind: "sheet" }, hop("sheet", sheetRow)),
      new Map(),
      new Set(),
    );
    expect(summary.sheet?.cells).toEqual([]);
    expect(summary.sheet?.row).toBe(7);
    expect(summary.steps).toBe(0);
  });
});

describe("sheetPlace", () => {
  const i18nT = ((text: string, values?: Record<string, unknown>) =>
    text.replace("{value0}", String(values?.value0))) as Parameters<
    typeof sheetPlace
  >[1];
  it("names cells first, then the row, then the file", () => {
    expect(sheetPlace({ fileName: "F", row: 7, cells: ["B7", "C7"] }, i18nT)).toBe("B7, C7");
    expect(sheetPlace({ fileName: "F", row: 7, cells: [] }, i18nT)).toBe("Row 7");
    expect(sheetPlace({ fileName: "F", row: null, cells: [] }, i18nT)).toBe("F");
  });
});
