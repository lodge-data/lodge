import { afterEach, describe, expect, it, vi } from "vitest";

import { materializeSpreadsheetWorkspace } from "@/modules/spreadsheet/api";

afterEach(() => vi.unstubAllGlobals());

describe("spreadsheet materialization API", () => {
  it("sends the visible workbook snapshot in the materialize request", async () => {
    const fetchMock = vi.fn().mockResolvedValue(
      new Response(
        JSON.stringify({
          datatable_id: "table-1",
          transaction_id: "transaction-1",
          row_count: 1,
          columns: [{ name: "name" }],
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      ),
    );
    vi.stubGlobal("fetch", fetchMock);
    const snapshot = { sheetOrder: ["sheet-1"], sheets: {} };

    await materializeSpreadsheetWorkspace("workspace-1", snapshot);

    expect(fetchMock).toHaveBeenCalledOnce();
    expect(fetchMock.mock.calls[0][0]).toBe(
      "/api/spreadsheet-workspaces/workspace-1/materialize",
    );
    expect(fetchMock.mock.calls[0][1]).toMatchObject({
      method: "POST",
      body: JSON.stringify({ state_json: snapshot }),
    });
  });
});
