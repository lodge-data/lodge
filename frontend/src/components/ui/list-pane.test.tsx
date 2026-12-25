// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { ListPane, ListPaneItem } from "./list-pane";
import { click, mount, query, type } from "./__tests__/mount";

describe("ListPane", () => {
  it("filters its items through a labelled search", async () => {
    const onQuery = vi.fn();
    const { host } = await mount(
      <ListPane label="Roles" query="" onQuery={onQuery}>
        <span />
      </ListPane>,
    );
    expect(query(host, "aside").getAttribute("aria-label")).toBe("Roles");
    const input = query<HTMLInputElement>(
      host,
      'input[aria-label="Filter Roles"]',
    );
    await type(input, "fin");
    expect(onQuery).toHaveBeenCalledWith("fin");
  });

  it("has no filter when the page does not filter", async () => {
    const { host } = await mount(
      <ListPane label="Roles">
        <span />
      </ListPane>,
    );
    expect(host.querySelector("input")).toBeNull();
  });
});

describe("ListPaneItem", () => {
  it("marks the current item and selects on click", async () => {
    const onSelect = vi.fn();
    const { host } = await mount(
      <ListPaneItem selected title="Finance" meta={4} onSelect={onSelect} />,
    );
    const item = query(host, "button");
    expect(item.getAttribute("aria-current")).toBe("true");
    expect(item.className).toContain("bg-surface-active");
    expect(item.textContent).toBe("Finance4");
    await click(item);
    expect(onSelect).toHaveBeenCalledOnce();
  });
});
