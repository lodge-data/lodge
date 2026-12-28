// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { Link, MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";

import { ShellSplitLayout } from "./ShellSplitLayout";

let root: Root;
let host: HTMLDivElement;

function setScreen(phone: boolean) {
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: phone && query === "(max-width: 767px)",
    addEventListener: () => {},
    removeEventListener: () => {},
  }));
}

async function render() {
  await act(async () => {
    root.render(
      <MemoryRouter>
        <ShellSplitLayout
          id="test"
          defaultPercent={12}
          collapsedPercent={3.5}
          maxPercent={22}
          sidebar={(collapsed, toggle) => (
            <div data-sidebar={collapsed ? "icons" : "full"}>
              <button type="button" onClick={toggle}>
                {collapsed ? "Expand" : "Collapse"}
              </button>
              <Link to="/library">Library</Link>
            </div>
          )}
        >
          <p>Page</p>
        </ShellSplitLayout>
      </MemoryRouter>,
    );
  });
}

const full = () => document.querySelector<HTMLElement>('[data-sidebar="full"]');
const icons = () => document.querySelector<HTMLElement>('[data-sidebar="icons"]');
const click = (element: Element | null | undefined) =>
  act(async () => {
    (element as HTMLElement).click();
  });

beforeEach(() => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  localStorage.clear();
  host = document.body.appendChild(document.createElement("div"));
  root = createRoot(host);
});

afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
  vi.unstubAllGlobals();
});

describe("ShellSplitLayout on a phone", () => {
  beforeEach(() => setScreen(true));

  it("opens the full sidebar over the page and keeps the icons", async () => {
    await render();
    expect(full()).toBeNull();
    await click(icons()?.querySelector("button"));
    expect(full()).not.toBeNull();
    expect(icons()).not.toBeNull();
    await click(full()?.querySelector("button"));
    expect(full()).toBeNull();
  });

  it("closes the sidebar when the person goes somewhere", async () => {
    await render();
    await click(icons()?.querySelector("button"));
    await click(full()?.querySelector("a"));
    expect(full()).toBeNull();
    expect(icons()).not.toBeNull();
  });

  it("leaves the width saved on a computer alone", async () => {
    localStorage.setItem("lodge:shell-split:test", "18");
    await render();
    await click(icons()?.querySelector("button"));
    expect(localStorage.getItem("lodge:shell-split:test")).toBe("18");
  });
});

it("collapses and expands in place on a computer", async () => {
  setScreen(false);
  await render();
  await click(full()?.querySelector("button"));
  expect(full()).toBeNull();
  await click(icons()?.querySelector("button"));
  expect(full()).not.toBeNull();
  expect(document.querySelector('[role="dialog"]')).toBeNull();
});
