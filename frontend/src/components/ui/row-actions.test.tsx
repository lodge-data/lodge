// @vitest-environment jsdom
import { act } from "react";
import { describe, expect, it, vi } from "vitest";
import { RowActions, RowMenu, RowRemoveAction } from "./row-actions";
import { click, mount, query } from "./__tests__/mount";

describe("RowActions", () => {
  it("shows on a selected row in the selected fill", async () => {
    const { host } = await mount(
      <RowActions selected>
        <button type="button">a</button>
      </RowActions>,
    );
    const bar = query(host, "div");
    expect(bar.className).toContain("flex");
    expect(bar.className).toContain("bg-surface-selected");
  });

  it("waits for row hover otherwise, in the hover fill", async () => {
    const { host } = await mount(
      <RowActions selected={false}>
        <button type="button">a</button>
      </RowActions>,
    );
    const bar = query(host, "div");
    expect(bar.className).toContain("hidden");
    expect(bar.className).toContain("group-hover/row:flex");
    expect(bar.className).toContain("bg-surface-hover");
  });
});

describe("RowMenu", () => {
  it("prepares the row before opening and never reaches the row", async () => {
    const onOpen = vi.fn();
    const onRow = vi.fn();
    const { host } = await mount(
      <div onClick={onRow} onPointerDown={onRow}>
        <RowMenu label="More actions for Revenue" onOpen={onOpen}>
          <span>menu</span>
        </RowMenu>
      </div>,
    );
    const trigger = query<HTMLButtonElement>(
      host,
      'button[aria-label="More actions for Revenue"]',
    );
    expect(trigger.tabIndex).toBe(-1);
    await act(async () => {
      trigger.dispatchEvent(new MouseEvent("pointerdown", { bubbles: true }));
    });
    expect(onOpen).toHaveBeenCalledOnce();
    await click(trigger);
    expect(onRow).not.toHaveBeenCalled();
  });
});

describe("RowRemoveAction", () => {
  it("is a labelled action revealed with the row", async () => {
    const onClick = vi.fn();
    const { host } = await mount(
      <RowRemoveAction label="Remove Ada" onClick={onClick} />,
    );
    const button = query(host, 'button[aria-label="Remove Ada"]');
    expect(button.className).toContain("group-hover/row:opacity-100");
    await click(button);
    expect(onClick).toHaveBeenCalledOnce();
  });
});
