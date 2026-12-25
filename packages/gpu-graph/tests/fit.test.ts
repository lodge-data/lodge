import { describe, expect, it } from "vitest";
import { shouldFitView, type FitViewRecord } from "../src/fit.ts";

const realSize = { width: 1200, height: 800 };

describe("shouldFitView", () => {
  it("fits on first mount when nothing has been fit yet", () => {
    expect(shouldFitView(null, 0, realSize)).toBe(true);
    expect(shouldFitView(null, 5, realSize)).toBe(true);
    // Even a 1x1 canvas fits on first mount; a later size-available pass corrects it.
    expect(shouldFitView(null, 0, { width: 1, height: 1 })).toBe(true);
  });

  it("fits whenever the fit token changes, regardless of an already-visible graph", () => {
    // A prior fit was recorded at token 3 with a real size (a graph is on
    // screen). Bumping the token (a fresh graph load, or the full graph
    // swapping in over a smaller window) must still re-fit so the
    // camera reframes the new node extent instead of staying on the old one.
    const lastFit: FitViewRecord = { fitToken: 3, width: 1200, height: 800 };
    expect(shouldFitView(lastFit, 4, realSize)).toBe(true);
  });

  it("does NOT fit on an ordinary resize once a real size was already fit", () => {
    // Same token, size was already real and merely changed: this is a window or
    // container resize and must not yank the camera from where the user left it.
    const lastFit: FitViewRecord = { fitToken: 2, width: 1200, height: 800 };
    expect(shouldFitView(lastFit, 2, { width: 1400, height: 900 })).toBe(false);
  });

  it("fits once when the canvas size first becomes measurable", () => {
    // First fit ran against a 1x1 canvas (layout not settled). When the real
    // size arrives with the same token, re-fit exactly once.
    const lastFit: FitViewRecord = { fitToken: 1, width: 1, height: 1 };
    expect(shouldFitView(lastFit, 1, realSize)).toBe(true);
  });

  it("does not fit while the canvas is still unmeasured", () => {
    const lastFit: FitViewRecord = { fitToken: 1, width: 1, height: 1 };
    expect(shouldFitView(lastFit, 1, { width: 1, height: 1 })).toBe(false);
    expect(shouldFitView(lastFit, 1, { width: 1, height: 800 })).toBe(false);
    expect(shouldFitView(lastFit, 1, { width: 1200, height: 1 })).toBe(false);
  });

  it("fits when both the token changed and the size became available", () => {
    const lastFit: FitViewRecord = { fitToken: 1, width: 1, height: 1 };
    expect(shouldFitView(lastFit, 2, realSize)).toBe(true);
  });
});
