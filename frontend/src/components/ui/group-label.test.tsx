// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";
import { GroupLabel } from "./group-label";
import { click, mount, query } from "./__tests__/mount";

describe("GroupLabel", () => {
  it("is plain sentence-case text by default", async () => {
    const { host } = await mount(<GroupLabel>Recent activity</GroupLabel>);
    const label = query(host, "div");
    expect(label.textContent).toBe("Recent activity");
    expect(label.className).not.toContain("uppercase");
    expect(host.querySelector("button")).toBeNull();
  });

  it("toggles a collapsible group and reports its state", async () => {
    const onToggle = vi.fn();
    const { host, rerender } = await mount(
      <GroupLabel expanded onToggle={onToggle}>
        System
      </GroupLabel>,
    );
    const button = query(host, "button");
    expect(button.getAttribute("aria-expanded")).toBe("true");
    await click(button);
    expect(onToggle).toHaveBeenCalledOnce();
    await rerender(
      <GroupLabel expanded={false} onToggle={onToggle}>
        System
      </GroupLabel>,
    );
    expect(query(host, "button").getAttribute("aria-expanded")).toBe("false");
  });
});
