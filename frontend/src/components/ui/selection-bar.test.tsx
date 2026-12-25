// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { ListStatus, SelectionBar } from "./selection-bar";
import { click, mount, query } from "./__tests__/mount";

describe("SelectionBar", () => {
  it("counts the selection and clears it", async () => {
    const onClear = vi.fn();
    const { host } = await mount(
      <SelectionBar count={3} onClear={onClear}>
        <button type="button">Share</button>
      </SelectionBar>,
    );
    expect(host.textContent).toContain("3 selected");
    expect(host.textContent).toContain("Share");
    await click(query(host, '[aria-label="Clear selection"]'));
    expect(onClear).toHaveBeenCalledOnce();
  });
});

describe("ListStatus", () => {
  it("is one polite live region", async () => {
    const { host } = await mount(
      <ListStatus data-library-status="">12 items</ListStatus>,
    );
    const status = query(host, '[role="status"]');
    expect(status.getAttribute("aria-live")).toBe("polite");
    expect(status.hasAttribute("data-library-status")).toBe(true);
    expect(status.textContent).toBe("12 items");
  });
});
