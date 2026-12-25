// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";

import { TAB_SIZE, WorkspaceTabStrip } from "./WorkspaceTabStrip";
import type { TabState } from "@/hooks/useWorkspaceTabs";

function tab(tabId: string, position: number): TabState {
  return {
    tabId,
    position,
    workspaceKind: "network",
    workspaceType: "network",
    workspaceId: `workspace-${tabId}`,
    workspaceName: `Workspace ${tabId.toUpperCase()}`,
    workspaceData: null,
    history: [],
    historyIndex: 0,
  };
}

function render(
  activeTabId: string | null,
  pickerOpen = false,
  tabs = [tab("a", 0), tab("b", 1), tab("c", 2)],
) {
  return renderToStaticMarkup(
    <WorkspaceTabStrip
      tabs={tabs}
      activeWork={[]}
      activeTabId={activeTabId}
      pickerOpen={pickerOpen}
      onSelectTab={() => undefined}
      onCloseTab={() => undefined}
      onReorderTabs={() => undefined}
      onRequestNewTab={() => undefined}
      onClosePicker={() => undefined}
    />,
  );
}

describe("WorkspaceTabStrip", () => {
  it("sizes every tab by the one shared rule rather than by its label", () => {
    expect(render("a").split(TAB_SIZE).length - 1).toBe(3);
  });

  it("sizes the picker's placeholder by that same rule", () => {
    expect(render("a", true).split(TAB_SIZE).length - 1).toBe(4);
  });

  it("gives only the selected tab the workspace background", () => {
    const html = render("b");

    const tabs = html.match(/<div[^>]+role="tab"[^>]*>/g) ?? [];
    expect(tabs).toHaveLength(3);
    expect(tabs.filter((tab) => tab.includes("bg-background"))).toEqual([
      expect.stringContaining('aria-selected="true"'),
    ]);
  });

  it("draws a separator only between two inactive tabs", () => {
    // a | b, then b is followed by the active c, and c ends the row.
    expect(render("c").split("h-3.5 w-px").length - 1).toBe(1);
    // a is active, so only the b/c boundary is separated.
    expect(render("a").split("h-3.5 w-px").length - 1).toBe(1);
    // Nothing active: a|b and b|c both get one, c still ends the row.
    expect(render(null).split("h-3.5 w-px").length - 1).toBe(2);
  });

  it("keeps the active tab's close button visible without a hover", () => {
    expect(render("a", false, [tab("a", 0)])).not.toContain("opacity-0");
    expect(render(null, false, [tab("a", 0)])).toContain("opacity-0");
  });
});

it.each([1, -1])(
  "previews and commits at half a tab of travel (direction %i)",
  async (direction) => {
    const host = document.createElement("div");
    document.body.append(host);
    const root = createRoot(host);
    const reorder = vi.fn();
    vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
    try {
      await act(async () =>
        root.render(
          <WorkspaceTabStrip
            tabs={[tab("a", 0), tab("b", 1), tab("c", 2)]}
            activeWork={[]}
            activeTabId="b"
            onReorderTabs={reorder}
            onSelectTab={() => {}}
            onCloseTab={() => {}}
            onRequestNewTab={() => {}}
          />,
        ),
      );
      const strip = host.querySelector<HTMLElement>('[role="tablist"]')!;
      const cell = host.querySelector<HTMLElement>(
        '[aria-label="Workspace B"]',
      )!;
      vi.spyOn(cell, "getBoundingClientRect").mockReturnValue(
        new DOMRect(200, 0, 200, 32),
      );
      const start = direction === 1 ? 205 : 395;
      const move = async (type: string, distance: number) => {
        const event = new MouseEvent(type, {
          bubbles: true,
          cancelable: true,
          clientX: start + direction * distance,
        });
        Object.defineProperty(event, "dataTransfer", {
          value: { setData: vi.fn() },
        });
        await act(async () =>
          (type === "dragstart" ? cell : strip).dispatchEvent(event),
        );
      };
      await move("dragstart", 0);
      await move("dragover", 90);
      expect(cell.style.transform).toBe("");
      await move("dragover", 110);
      expect(cell.style.transform).toBe(`translateX(${direction * 100}%)`);
      await move("dragover", 90);
      expect(cell.style.transform).toBe("");
      expect(reorder).not.toHaveBeenCalled();
      await move("drop", 110);
      expect(reorder).toHaveBeenCalledExactlyOnceWith(
        direction === 1 ? ["a", "c", "b"] : ["b", "a", "c"],
      );
    } finally {
      await act(async () => root.unmount());
      host.remove();
      vi.unstubAllGlobals();
    }
  },
);
