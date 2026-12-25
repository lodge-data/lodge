// @vitest-environment jsdom
import { IconLayoutGrid, IconList } from "@tabler/icons-react";
import { describe, expect, it, vi } from "vitest";
import { SegmentedControl } from "./segmented-control";
import { click, key, mount } from "./__tests__/mount";

const OPTIONS = [
  { value: "list", label: "List layout", icon: IconList },
  { value: "grid", label: "Grid layout", icon: IconLayoutGrid },
] as const;

async function render(value: "list" | "grid", onChange = vi.fn()) {
  const { host } = await mount(
    <SegmentedControl
      label="Layout"
      value={value}
      options={[...OPTIONS]}
      onChange={onChange}
    />,
  );
  const radios = [
    ...host.querySelectorAll<HTMLButtonElement>('[role="radio"]'),
  ];
  return { host, radios, onChange };
}

describe("SegmentedControl", () => {
  it("checks the current option and keeps only it in the tab order", async () => {
    const { host, radios } = await render("list");
    expect(
      host.querySelector('[role="radiogroup"]')?.getAttribute("aria-label"),
    ).toBe("Layout");
    expect(radios.map((radio) => radio.getAttribute("aria-checked"))).toEqual([
      "true",
      "false",
    ]);
    expect(radios.map((radio) => radio.tabIndex)).toEqual([0, -1]);
  });

  it("chooses on click", async () => {
    const { radios, onChange } = await render("list");
    await click(radios[1]);
    expect(onChange).toHaveBeenCalledWith("grid");
  });

  it("moves the choice with arrow keys, wrapping around", async () => {
    const { radios, onChange } = await render("grid");
    await key(radios[1], "ArrowRight");
    expect(onChange).toHaveBeenCalledWith("list");
    expect(document.activeElement).toBe(radios[0]);
  });
});
