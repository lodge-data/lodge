// @vitest-environment jsdom
import { describe, expect, it, vi } from "vitest";

import { showFailure, showOpening, showWaiting } from "./launchTab";

function fakeTab(closed = false) {
  return {
    closed,
    document: document.implementation.createHTMLDocument(""),
    close: vi.fn(),
  } as unknown as Window & { close: ReturnType<typeof vi.fn> };
}

describe("launchTab", () => {
  it("writes names as text, never as markup", () => {
    const tab = fakeTab();

    showOpening(tab, {
      app: "<img src=x onerror=alert(1)>",
      person: "<b>Eve</b>",
    });

    expect(tab.document.querySelector("b")).toBeNull();
    expect(tab.document.querySelectorAll("img")).toHaveLength(1);
    expect(tab.document.querySelector("h1")?.textContent).toBe(
      "Opening <img src=x onerror=alert(1)> as <b>Eve</b>…",
    );
  });

  it("replaces the page on each update instead of stacking it", () => {
    const tab = fakeTab();
    const opening = { app: "Ops", person: "Will" };

    showOpening(tab, opening);
    showWaiting(tab, opening, "queued", 2500);
    showWaiting(tab, opening, "running", 3000);

    expect(tab.document.querySelectorAll("main")).toHaveLength(1);
    expect(tab.document.querySelectorAll("style")).toHaveLength(1);
    expect(tab.document.body.textContent).toContain(
      "Preparing what they can see. 3 s",
    );
    expect(tab.document.querySelector(".spinner")).not.toBeNull();
  });

  it("lets the person close a failed tab", () => {
    const tab = fakeTab();

    showFailure(tab, { app: "Ops", person: "Will" }, "The session ended.");
    tab.document.querySelector("button")?.click();

    expect(tab.document.querySelector(".spinner")).toBeNull();
    expect(tab.close).toHaveBeenCalledTimes(1);
  });

  it("leaves a tab the person already closed alone", () => {
    const tab = fakeTab(true);

    showOpening(tab, { app: "Ops", person: "Will" });

    expect(tab.document.body.childElementCount).toBe(0);
  });

  it("says only what it knows when the step's state is not reported", () => {
    const tab = fakeTab();

    showWaiting(tab, { app: "Ops", person: "Will" }, null, 1500);

    expect(tab.document.querySelector("p")?.textContent).toBe(
      "Preparing their view.",
    );
  });
});
