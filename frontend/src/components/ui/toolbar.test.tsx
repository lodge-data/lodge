// @vitest-environment jsdom
import { act } from "react";
import { describe, expect, it, vi } from "vitest";
import { mount, click, query } from "./__tests__/mount";
import { Breadcrumbs, Toolbar, ToolbarActions } from "./toolbar";

describe("Toolbar", () => {
  it("is a labelled toolbar sized by density", async () => {
    const { host } = await mount(
      <>
        <Toolbar label="Library controls">
          <button type="button">a</button>
        </Toolbar>
        <Toolbar label="Pane controls" density="compact">
          <button type="button">b</button>
        </Toolbar>
      </>,
    );
    const [page, pane] = host.querySelectorAll('[role="toolbar"]');
    expect(page.getAttribute("aria-label")).toBe("Library controls");
    expect(page.className).toContain("min-h-16");
    expect(pane.className).toContain("min-h-10");
  });
});

describe("ToolbarActions", () => {
  it("groups the trailing controls with the toolbar's gap", async () => {
    const { host } = await mount(
      <Toolbar label="Library controls">
        <ToolbarActions>
          <button type="button">a</button>
          <button type="button">b</button>
        </ToolbarActions>
      </Toolbar>,
    );
    const group = query(host, '[role="toolbar"] > div');
    expect(group.querySelectorAll("button")).toHaveLength(2);
    expect(group.className).toContain("gap-x-[inherit]");
  });
});

describe("Breadcrumbs", () => {
  it("takes the whole path as its basis so later controls wrap instead", async () => {
    const { host } = await mount(
      <Breadcrumbs label="Folder path" crumbs={[]} title="Starred" />,
    );
    expect(query(host, "nav").className).toContain("flex-initial");
  });

  it("shows the title when there is no path", async () => {
    const { host } = await mount(
      <Breadcrumbs label="Folder path" crumbs={[]} title="Starred" />,
    );
    expect(query(host, "nav").textContent).toBe("Starred");
  });

  it("navigates from parent crumbs and marks the current one", async () => {
    const onRoot = vi.fn();
    const { host } = await mount(
      <Breadcrumbs
        label="Folder path"
        title="Library"
        crumbs={[
          { id: "root", label: "Library", onSelect: onRoot },
          { id: "q3", label: "Q3", onSelect: vi.fn() },
        ]}
      />,
    );
    await click(query(host, "button"));
    expect(onRoot).toHaveBeenCalledOnce();
    const current = query(host, '[aria-current="page"]');
    expect(current.textContent).toBe("Q3");
    expect(current.tagName).toBe("SPAN");
  });

  it("opens the current crumb's menu when one is given", async () => {
    const { host } = await mount(
      <Breadcrumbs
        label="Folder path"
        title="Library"
        crumbs={[{ id: "q3", label: "Q3" }]}
        currentMenu={<span>New</span>}
      />,
    );
    const current = query(host, '[aria-current="page"]');
    expect(current.tagName).toBe("BUTTON");
    expect(current.getAttribute("aria-haspopup")).toBe("menu");
  });

  it("takes drops on a crumb and clears the highlight", async () => {
    const onDrop = vi.fn();
    const { host } = await mount(
      <Breadcrumbs
        label="Folder path"
        title="Library"
        crumbs={[
          { id: "root", label: "Library", drop: { onDrop } },
          { id: "q3", label: "Q3" },
        ]}
      />,
    );
    const crumb = query(host, "button");
    await act(async () => {
      crumb.dispatchEvent(new Event("dragover", { bubbles: true }));
    });
    expect(crumb.dataset.drop).toBe("true");
    await act(async () => {
      crumb.dispatchEvent(new Event("drop", { bubbles: true }));
    });
    expect(onDrop).toHaveBeenCalledOnce();
    expect(crumb.dataset.drop).toBeUndefined();
  });
});
