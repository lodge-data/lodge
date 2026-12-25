import { describe, expect, it } from "vitest";
import { readLodgeCustomSlot } from "./customLodge";

describe("readLodgeCustomSlot", () => {
  it("reads a server-backed DataTable descriptor", () => {
    expect(
      readLodgeCustomSlot({
        custom: {
          lodge: {
            data_table_id: "table-1",
            row_ids: [],
            view_mode: "server_backed",
            total_rows: 4_988,
          },
        },
      }),
    ).toEqual({
      columns: null,
      data_table_id: "table-1",
      row_ids: [],
      view_mode: "server_backed",
      total_rows: 4_988,
    });
  });

  it("ignores malformed descriptor fields", () => {
    expect(
      readLodgeCustomSlot({
        custom: {
          lodge: {
            data_table_id: 42,
            row_ids: "all",
            view_mode: "editable",
            total_rows: -1,
          },
        },
      }),
    ).toEqual({
      columns: null,
      data_table_id: null,
      row_ids: null,
      view_mode: null,
      total_rows: null,
    });
  });
});
