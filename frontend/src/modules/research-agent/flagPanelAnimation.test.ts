import { afterEach, describe, expect, it, vi } from "vitest";

import { PANEL_ANIMATION_CLASS, PANEL_ANIMATION_MS } from "./researchViewConstants";
import { flagPanelAnimation } from "./ResearchViewModel";

function fakeGroup() {
  const classes = new Set<string>();
  return {
    classes,
    element: {
      style: { removeProperty: vi.fn() },
      classList: {
        add: (name: string) => classes.add(name),
        remove: (name: string) => classes.delete(name),
      },
    } as unknown as HTMLElement,
  };
}

afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

describe("flagPanelAnimation", () => {
  it("flags the slide for a visible document and clears it afterwards", () => {
    vi.useFakeTimers();
    vi.stubGlobal("document", { visibilityState: "visible" });
    const group = fakeGroup();

    expect(flagPanelAnimation(group.element)).not.toBeNull();
    expect(group.classes.has(PANEL_ANIMATION_CLASS)).toBe(true);
    vi.runAllTimers();
    expect(group.classes.has(PANEL_ANIMATION_CLASS)).toBe(false);
  });

  it("allows a reversed slide to finish before clearing the transition", () => {
    vi.useFakeTimers();
    vi.stubGlobal("document", { visibilityState: "visible" });
    const group = fakeGroup();
    flagPanelAnimation(group.element);
    vi.advanceTimersByTime(PANEL_ANIMATION_MS - 1);
    flagPanelAnimation(group.element);
    vi.advanceTimersByTime(1);
    expect(group.classes.has(PANEL_ANIMATION_CLASS)).toBe(true);
    vi.runAllTimers();
    expect(group.classes.has(PANEL_ANIMATION_CLASS)).toBe(false);
  });

  it("never animates a document that renders no frames", () => {
    // A transition in a hidden document never advances, leaving the pane
    // (and any app frame in it) at the width the slide started from.
    vi.stubGlobal("document", { visibilityState: "hidden" });
    const group = fakeGroup();

    expect(flagPanelAnimation(group.element)).toBeNull();
    expect(group.classes.has(PANEL_ANIMATION_CLASS)).toBe(false);
  });
});
