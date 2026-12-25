// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { ChipGroup, FilterChip, ToggleChip } from "./chip";
import { click, mount, query } from "./__tests__/mount";

describe("FilterChip", () => {
  it("names the filter at rest without a clear button", async () => {
    const { host } = await mount(
      <FilterChip label="Type" value={null} onClear={vi.fn()}>
        <span />
      </FilterChip>,
    );
    expect(host.textContent).toBe("Type");
    expect(host.querySelector('[aria-label="Clear Type filter"]')).toBeNull();
  });

  it("shows the chosen value in the active fill and clears it", async () => {
    const onClear = vi.fn();
    const { host } = await mount(
      <FilterChip label="Type" value="Table" onClear={onClear}>
        <span />
      </FilterChip>,
    );
    expect(host.textContent).toContain("Table");
    expect(query(host, "span").className).toContain("selection-glass");
    await click(query(host, '[aria-label="Clear Type filter"]'));
    expect(onClear).toHaveBeenCalledOnce();
  });
});

describe("ToggleChip", () => {
  it("toggles with aria-pressed", async () => {
    const onToggle = vi.fn();
    const { host } = await mount(
      <ToggleChip pressed onToggle={onToggle}>
        Finance
      </ToggleChip>,
    );
    const chip = query(host, "button");
    expect(chip.getAttribute("aria-pressed")).toBe("true");
    await click(chip);
    expect(onToggle).toHaveBeenCalledOnce();
  });
});

describe("ChipGroup", () => {
  it("turns an item on or off by its current state", async () => {
    const onToggle = vi.fn();
    const { host } = await mount(
      <ChipGroup
        label="Regions"
        items={[
          { id: "eu", name: "EU" },
          { id: "us", name: "US" },
        ]}
        selected={["eu"]}
        onToggle={onToggle}
      />,
    );
    expect(query(host, '[role="group"]').getAttribute("aria-label")).toBe(
      "Regions",
    );
    const [eu, us] = host.querySelectorAll("button");
    await click(eu);
    await click(us);
    expect(onToggle.mock.calls).toEqual([
      ["eu", false],
      ["us", true],
    ]);
  });
});
