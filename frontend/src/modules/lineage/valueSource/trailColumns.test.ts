import { describe, expect, it } from "vitest";
import { columnsAlongTrail } from "./trailColumns";
import type { RowOrigin } from "./rowOriginApi";
import type { TrailHop, TrailPath } from "./trailModel";
import type { ValueSource } from "./valueSourceModel";

const source = {
  id: "master",
  kind: "datatable",
  rowKey: "r",
  transactionId: "tx",
  columns: ["display"],
} as ValueSource;
function hop(
  tableId: string,
  cells: { column: string; value: unknown }[],
  deps: RowOrigin["column_sources"] = {},
): TrailHop {
  return {
    key: `${tableId}|tx|key:r`,
    selector: { tableId, rowKey: "r", transactionId: "tx" },
    load: {
      status: "ready",
      data: { row: { row_id: "r", cells }, column_sources: deps } as RowOrigin,
    },
  };
}
function path(...hops: TrailHop[]): TrailPath {
  return { key: "p", hops, end: { kind: "sheet" } };
}

describe("columns along a trail", () => {
  it("follows renamed and computed dependencies across every step", () => {
    const p = path(
      hop("master", [{ column: "display", value: "ANN LEE" }], {
        display: [{ table_id: "middle", column: "full" }],
      }),
      hop("middle", [{ column: "full", value: "Ann Lee" }], {
        full: [
          { table_id: "sheet", column: "first" },
          { table_id: "sheet", column: "last" },
        ],
      }),
      hop("sheet", [
        { column: "first", value: "Ann" },
        { column: "last", value: "Lee" },
      ]),
    );
    expect([...columnsAlongTrail(p, [source], "name").values()]).toEqual([
      { names: ["display"], recorded: true },
      { names: ["full"], recorded: true },
      { names: ["first", "last"], recorded: true },
    ]);
  });
  it("labels coincidental matches separately and identifies whole-entity labels", () => {
    const p = path(
      hop("master", [{ column: "name", value: "Ann" }]),
      hop("sheet", [{ column: "first", value: "Ann" }]),
    );
    expect([
      ...columnsAlongTrail(p, [{ ...source, columns: [] }], "Ann").values(),
    ]).toEqual([
      { names: ["name"], recorded: false },
      { names: ["first"], recorded: false },
    ]);
  });
  it("never uses value equality when recorded evidence names another row", () => {
    const p = path(
      hop("master", [{ column: "display", value: "same" }], {
        display: [
          {
            table_id: "sheet",
            column: "other",
            row_id: "different",
            transaction_id: "tx",
          },
        ],
      }),
      hop("sheet", [{ column: "same", value: "same" }]),
    );
    expect(
      columnsAlongTrail(p, [source], "same").get("sheet|tx|key:r"),
    ).toEqual({ names: [], recorded: true });
  });
});
