// @vitest-environment jsdom
import { act, useEffect } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  fetch: vi.fn(),
  jump: vi.fn(),
  version: "",
}));
vi.mock("@/modules/lineage/valueSource/rowOriginApi", () => ({
  fetchRowOrigin: mocks.fetch,
}));
vi.mock("./ServerBackedUniverView", () => ({
  ServerBackedUniverView: (props: {
    transactionId: string;
    onReady: () => void;
    snapshotRef: { current: unknown };
    jumpToSelectionRef: { current: unknown };
  }) => {
    useEffect(() => {
      mocks.version = props.transactionId;
      props.snapshotRef.current = () => ({
        sheets: {
          sheet: {
            cellData: {
              0: { 0: { v: "name" }, 1: { v: "amount" }, 2: { v: "due" } },
            },
          },
        },
      });
      props.jumpToSelectionRef.current = mocks.jump;
      props.onReady();
    }, [props]);
    return (
      <div data-testid="grid" tabIndex={0}>
        Grid
      </div>
    );
  },
}));
import { SourceTableView } from "./SourceTableView";

let root: Root;
let host: HTMLDivElement;
beforeEach(() => {
  (
    globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  ).IS_REACT_ACT_ENVIRONMENT = true;
  vi.clearAllMocks();
  mocks.fetch.mockResolvedValue({
    table: { id: "table", name: "Payments" },
    transaction_id: "saved-version",
    found: true,
    row: {
      number: 25,
      row_id: "r25",
      matching_rows: 1,
      cells: [
        { column: "name", value: "Ann" },
        { column: "amount", value: 125 },
        { column: "due", value: "June" },
      ],
    },
  });
  host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

it("selects individual source cells and wraps with buttons and keyboard in the cited version", async () => {
  await act(async () =>
    root.render(
      <SourceTableView
        tableId="table"
        locator={{
          row_key: "r25",
          columns: ["amount", "due"],
          transaction_id: "saved-version",
        }}
      />,
    ),
  );
  expect(mocks.fetch.mock.calls[0][0]).toEqual({
    tableId: "table",
    rowKey: "r25",
    transactionId: "saved-version",
  });
  expect(mocks.version).toBe("saved-version");
  expect(mocks.jump).toHaveBeenLastCalledWith({
    sheetId: "sheet",
    startRow: 25,
    endRow: 25,
    startColumn: 1,
    endColumn: 1,
  });
  await act(async () =>
    host
      .querySelector<HTMLButtonElement>('[aria-label="Next source cell"]')!
      .click(),
  );
  expect(host.textContent).toContain("Source cell 2 of 2");
  expect(mocks.jump).toHaveBeenLastCalledWith({
    sheetId: "sheet",
    startRow: 25,
    endRow: 25,
    startColumn: 2,
    endColumn: 2,
  });
  await act(async () =>
    host
      .querySelector('[data-testid="grid"]')!
      .dispatchEvent(
        new KeyboardEvent("keydown", { key: "Enter", bubbles: true }),
      ),
  );
  expect(host.textContent).toContain("Source cell 1 of 2");
  await act(async () =>
    host.querySelector('[data-testid="grid"]')!.dispatchEvent(
      new KeyboardEvent("keydown", {
        key: "Enter",
        shiftKey: true,
        bubbles: true,
      }),
    ),
  );
  expect(host.textContent).toContain("Source cell 2 of 2");
  await act(async () =>
    host
      .querySelector('[data-testid="grid"]')!
      .dispatchEvent(
        new KeyboardEvent("keydown", { key: "Escape", bubbles: true }),
      ),
  );
  expect(host.querySelector('[role="toolbar"]')).toBeNull();
});

it("does not substitute an entire row when cited columns are unavailable", async () => {
  await act(async () =>
    root.render(
      <SourceTableView
        tableId="table"
        locator={{ row_key: "r25", columns: ["removed"] }}
      />,
    ),
  );
  expect(host.textContent).toContain("The cited columns are unavailable.");
  expect(mocks.jump).not.toHaveBeenCalled();
});

it("shows a failed source read", async () => {
  mocks.fetch.mockRejectedValue(new Error("Version unavailable"));
  await act(async () =>
    root.render(
      <SourceTableView
        tableId="table"
        locator={{ row_key: "r25", columns: ["amount"] }}
      />,
    ),
  );
  expect(host.querySelector('[role="alert"]')?.textContent).toBe(
    "Version unavailable",
  );
});
