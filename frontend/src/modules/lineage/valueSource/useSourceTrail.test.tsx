// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { useSourceTrail } from "./useSourceTrail";
const mocks = vi.hoisted(() => ({ fetch: vi.fn() }));
vi.mock("./rowOriginApi", async (original) => ({
  ...(await original<typeof import("./rowOriginApi")>()),
  fetchRowOrigin: mocks.fetch,
}));

it("rechecks freshness on focus while retaining the cited version", async () => {
  (
    globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  ).IS_REACT_ACT_ENVIRONMENT = true;
  const origin = {
    table: { id: "table", name: "Table" },
    transaction_id: "cited",
    found: true,
    row: { number: 1, row_id: "row", cells: [] },
    sources: null,
    sheet: null,
    is_current: true,
  };
  mocks.fetch.mockResolvedValue(origin);
  function Inspector() {
    const trail = useSourceTrail([
      { tableId: "table", rowId: "row", transactionId: "cited" },
    ]);
    const load = trail.paths[0]?.hops[0]?.load;
    return (
      <span>
        {load?.status === "ready" ? String(load.data.is_current) : "loading"}
        {trail.refreshing ? " refreshing" : ""}
      </span>
    );
  }
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => root.render(<Inspector />));
    expect(host.textContent).toBe("true");
    let resolveRefresh!: (value: typeof origin) => void;
    mocks.fetch.mockReturnValue(new Promise<typeof origin>((resolve) => {
      resolveRefresh = resolve;
    }));
    await act(async () => window.dispatchEvent(new Event("focus")));
    expect(host.textContent).toBe("true refreshing");
    await act(async () => resolveRefresh({ ...origin, is_current: false }));
    expect(host.textContent).toBe("false");
    expect(
      mocks.fetch.mock.calls.every(
        ([selector]) => selector.transactionId === "cited",
      ),
    ).toBe(true);
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});

it("discards earlier source pages when a live row changes version", async () => {
  const row = (id: string) => ({
    table_id: id,
    table_name: id,
    row_id: id,
    transaction_id: "input",
  });
  const base = {
    table: { id: "root", name: "Root" },
    found: true,
    producer: null,
    sheet: null,
    row: { number: 1, row_id: "r", matching_rows: 1, cells: [] },
  };
  let version = "first";
  mocks.fetch.mockImplementation(async (selector, offset) =>
    selector.tableId === "root"
      ? {
          ...base,
          transaction_id: version,
          sources: {
            status: "recorded",
            reason: null,
            total: version === "first" ? 2 : 1,
            listed: version === "first" ? 2 : 1,
            withheld: 0,
            unnamed: 0,
            next_offset: offset ? null : 1,
            inputs: [],
            rows: [
              row(
                version === "first"
                  ? offset
                    ? "old-second"
                    : "old-first"
                  : "new-input",
              ),
            ],
          },
        }
      : {
          ...base,
          table: { id: selector.tableId, name: selector.tableId },
          transaction_id: "input",
          sources: null,
        },
  );
  let trail: ReturnType<typeof useSourceTrail>;
  function Inspector() {
    trail = useSourceTrail([
      { tableId: "root", rowId: "r", transactionId: null },
    ]);
    return (
      <span>
        {trail.paths
          .flatMap((p) => p.hops.slice(1).map((h) => h.selector.tableId))
          .join(",")}
      </span>
    );
  }
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => root.render(<Inspector />));
    await act(async () => trail.loadMore(trail.paths[0].hops[0].key));
    expect(host.textContent).toBe("old-first,old-second");
    expect(
      mocks.fetch.mock.calls.some(
        ([selector, offset]) =>
          offset === 1 && selector.transactionId === "first",
      ),
    ).toBe(true);
    version = "second";
    await act(async () => window.dispatchEvent(new Event("focus")));
    expect(host.textContent).toBe("new-input");
  } finally {
    await act(async () => root.unmount());
    host.remove();
  }
});
