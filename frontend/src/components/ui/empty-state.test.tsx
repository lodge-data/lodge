// @vitest-environment jsdom
import { IconStar } from "@tabler/icons-react";
import { describe, expect, it } from "vitest";
import { EmptyState } from "./empty-state";
import { mount, query } from "./__tests__/mount";

describe("EmptyState", () => {
  it("fills a list area with an icon disc on a page", async () => {
    const { host } = await mount(
      <EmptyState
        variant="page"
        icon={IconStar}
        title="No starred items"
        description="Star things you want to find quickly."
      />,
    );
    expect(host.querySelector("svg")).not.toBeNull();
    expect(host.textContent).toContain("No starred items");
    expect(query(host, "div").className).toContain("min-h-72");
  });

  it("sits in a dashed box inline, with an optional action", async () => {
    const { host } = await mount(
      <EmptyState
        title="No rules yet"
        action={<button type="button">Add rule</button>}
      />,
    );
    expect(query(host, "div").className).toContain("border-dashed");
    expect(query(host, "button").textContent).toBe("Add rule");
    expect(host.querySelector("svg")).toBeNull();
  });

  it("shrinks the page variant in compact workspace panes", async () => {
    const { host } = await mount(
      <EmptyState
        variant="page"
        density="compact"
        icon={IconStar}
        title="No snapshots yet"
      />,
    );
    const box = query(host, "div");
    expect(box.className).toContain("min-h-40");
    expect(query(host, "span").className).toContain("size-10");
  });
});
