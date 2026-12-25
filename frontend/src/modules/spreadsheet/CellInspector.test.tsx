// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { CellInspector } from "./CellInspector";
import { click, mount, query } from "@/components/ui/__tests__/mount";

describe("CellInspector", () => {
  it("invites selection before a cell is chosen", async () => {
    const { host } = await mount(
      <CellInspector cell={null} open={false} onOpenChange={vi.fn()} />,
    );
    expect(
      query(host, '[data-testid="cell-inspector-bar"]').textContent,
    ).toContain("Select a cell");
  });

  it("previews the cell and opens the full value", async () => {
    const onOpenChange = vi.fn();
    const cell = {
      row: 86,
      columnIndex: 16,
      address: "Q87",
      column: "memberships",
      value: '[{"project": {"name": "Board"}}]',
    };
    const { host, rerender } = await mount(
      <CellInspector cell={cell} open={false} onOpenChange={onOpenChange} />,
    );
    const bar = query(host, '[data-testid="cell-inspector-bar"]');
    expect(bar.textContent).toContain("Q87 · memberships");
    await click(query(host, 'button[aria-label="Open the full cell value"]'));
    expect(onOpenChange).toHaveBeenCalledWith(true);
    await rerender(
      <CellInspector cell={cell} open onOpenChange={onOpenChange} />,
    );
    const tree = document.body.querySelector('[data-testid="json-tree"]');
    expect(tree?.textContent).toContain("project");
  });

  it("shows plain text wrapped rather than as a tree", async () => {
    const cell = {
      row: 86,
      columnIndex: 17,
      address: "R87",
      column: "name",
      value: "Harbor Cryotherapy",
    };
    await mount(<CellInspector cell={cell} open onOpenChange={vi.fn()} />);
    expect(document.body.querySelector('[data-testid="json-tree"]')).toBeNull();
    expect(document.body.textContent).toContain("Harbor Cryotherapy");
  });
});
