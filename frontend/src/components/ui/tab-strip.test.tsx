// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { TabStrip } from "./tab-strip";
import { click, key, mount } from "./__tests__/mount";

const TABS = [
  { id: "people", label: "People" },
  { id: "rules", label: "Rules" },
  { id: "jobs", label: "Jobs" },
];

async function render(value: string) {
  const onChange = vi.fn();
  const { host } = await mount(
    <TabStrip
      label="Access control sections"
      tabs={TABS}
      value={value}
      onChange={onChange}
    />,
  );
  const tabs = [...host.querySelectorAll<HTMLButtonElement>('[role="tab"]')];
  return { host, tabs, onChange };
}

describe("TabStrip", () => {
  it("selects the current tab and keeps only it tabbable", async () => {
    const { host, tabs } = await render("rules");
    expect(
      host.querySelector('[role="tablist"]')?.getAttribute("aria-label"),
    ).toBe("Access control sections");
    expect(tabs.map((tab) => tab.getAttribute("aria-selected"))).toEqual([
      "false",
      "true",
      "false",
    ]);
    expect(tabs.map((tab) => tab.tabIndex)).toEqual([-1, 0, -1]);
  });

  it("changes on click", async () => {
    const { tabs, onChange } = await render("people");
    await click(tabs[2]);
    expect(onChange).toHaveBeenCalledWith("jobs");
  });

  it("moves with arrows, Home and End", async () => {
    const { tabs, onChange } = await render("people");
    await key(tabs[0], "ArrowLeft");
    await key(tabs[0], "ArrowRight");
    await key(tabs[0], "End");
    await key(tabs[2], "Home");
    expect(onChange.mock.calls.map(([id]) => id)).toEqual([
      "jobs",
      "rules",
      "jobs",
      "people",
    ]);
    expect(document.activeElement).toBe(tabs[0]);
  });
});
