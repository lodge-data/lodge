// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { SearchField } from "./search-field";
import { click, mount, query, type } from "./__tests__/mount";

describe("SearchField", () => {
  it("reports typed text and passes attributes to the input", async () => {
    const onValueChange = vi.fn();
    const { host } = await mount(
      <SearchField
        data-library-search
        label="Search Library"
        placeholder="Search in Library"
        value=""
        onValueChange={onValueChange}
      />,
    );
    const input = query<HTMLInputElement>(host, "input");
    expect(input.getAttribute("aria-label")).toBe("Search Library");
    expect(input.hasAttribute("data-library-search")).toBe(true);
    expect(input.type).toBe("text");
    await type(input, "rev");
    expect(onValueChange).toHaveBeenCalledWith("rev");
  });

  it("offers a clear button only while there is a query", async () => {
    const onValueChange = vi.fn();
    const { host, rerender } = await mount(
      <SearchField label="Search" value="" onValueChange={onValueChange} />,
    );
    expect(host.querySelector("button")).toBeNull();
    await rerender(
      <SearchField label="Search" value="rev" onValueChange={onValueChange} />,
    );
    await click(query(host, 'button[aria-label="Clear search"]'));
    expect(onValueChange).toHaveBeenCalledWith("");
  });

  it("is a pill sized by density", async () => {
    const { host } = await mount(
      <SearchField
        label="Filter"
        density="compact"
        value=""
        onValueChange={() => undefined}
      />,
    );
    const input = query(host, "input");
    expect(input.className).toContain("rounded-full");
    expect(input.className).toContain("h-7");
  });
});
