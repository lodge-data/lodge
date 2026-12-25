import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { TableTransactionList } from "./TableTransactionList";
import type { DataTableTransactionRead } from "./api";

const transaction = (id: string, rowCount: number | null): DataTableTransactionRead => ({
  id, datatable_id: "table", parent_transaction_id: null, transaction_type: "snapshot",
  row_count: rowCount, effective_row_count: rowCount, is_current: false,
  committed_at: "2026-01-01T12:00:00Z", committed_by: null, schema_snapshot: [], message: null,
});

describe("governed transaction counts", () => {
  it("renders an uncounted transaction without inventing an empty population", () => {
    const markup = renderToStaticMarkup(<TableTransactionList
      transactions={[transaction("not-counted", null)]} transactionId={null} busyKey={null}
      onPin={() => undefined} />);
    expect(markup).toContain("Not counted");
    expect(markup).not.toContain("0 rows");
    expect(markup).toContain('data-testid="transaction-pin-not-counted"');
  });
  it("keeps a certified zero distinct from an unavailable count", () => {
    const markup = renderToStaticMarkup(<TableTransactionList
      transactions={[transaction("empty", 0)]} transactionId="empty" busyKey={null}
      onPin={() => undefined} />);
    expect(markup).toContain("0 rows");
    expect(markup).not.toContain("Not counted");
    expect(markup).toContain("pinned");
  });
});
