// @vitest-environment jsdom
import { act, useRef } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useComposerHeight } from "./useComposerHeight";

(
  globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }
).IS_REACT_ACT_ENVIRONMENT = true;
const host = document.createElement("div");
const root = createRoot(host);
let width = 0;
let contentHeight = 800;
let notify: () => void;
const disconnect = vi.fn();
let frameCallback: FrameRequestCallback;
const cancelFrame = vi.fn();
vi.stubGlobal("requestAnimationFrame", (callback: FrameRequestCallback) => {
  frameCallback = callback;
  return 1;
});
vi.stubGlobal("cancelAnimationFrame", cancelFrame);
beforeEach(() => cancelFrame.mockClear());
vi.stubGlobal(
  "ResizeObserver",
  class {
    constructor(callback: () => void) {
      notify = callback;
    }
    observe() {}
    disconnect = disconnect;
  },
);
function Composer({ input }: { input: string }) {
  const ref = useRef<HTMLTextAreaElement>(null);
  useComposerHeight(ref, input);
  return <textarea ref={ref} defaultValue={input} />;
}
function render(input: string) {
  act(() => root.render(<Composer input={input} />));
}
afterEach(() => {
  act(() => root.render(null));
  vi.restoreAllMocks();
});
function measurements() {
  vi.spyOn(
    HTMLTextAreaElement.prototype,
    "getBoundingClientRect",
  ).mockImplementation(() => ({ width }) as DOMRect);
  vi.spyOn(
    HTMLTextAreaElement.prototype,
    "scrollHeight",
    "get",
  ).mockImplementation(() => contentHeight);
}

describe("chat composer height", () => {
  it("keeps an empty composer compact even with stale oversized measurements", () => {
    measurements();
    width = 600;
    render("");
    expect(host.querySelector("textarea")?.style.height).toBe("40px");
  });
  it("remeasures hidden panes when revealed and shrinks as their width grows", () => {
    measurements();
    width = 0;
    render("A wrapped draft");
    width = 180;
    act(() => notify());
    expect(host.querySelector("textarea")?.style.height).not.toBe("160px");
    act(() => frameCallback(0));
    expect(host.querySelector("textarea")?.style.height).toBe("160px");
    width = 800;
    contentHeight = 60;
    act(() => notify());
    act(() => frameCallback(0));
    expect(host.querySelector("textarea")?.style.height).toBe("60px");
    render("");
    expect(host.querySelector("textarea")?.style.height).toBe("40px");
    act(() => root.render(null));
    expect(disconnect).toHaveBeenCalled();
  });
  it("cancels a queued resize when the composer unmounts", () => {
    measurements();
    width = 600;
    render("Draft");
    width = 200;
    act(() => notify());
    act(() => root.render(null));
    expect(cancelFrame).toHaveBeenCalledWith(1);
  });
});
