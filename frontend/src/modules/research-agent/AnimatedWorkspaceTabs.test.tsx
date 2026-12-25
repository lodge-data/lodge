// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { AnimatedWorkspaceTabs } from "./AnimatedWorkspaceTabs";

it("keeps closing tabs inert and revives the same cell if reopened mid-slide", async () => {
  vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);
  vi.useFakeTimers();
  const host = document.createElement("div");
  const root = createRoot(host);
  const show = (ids: string[]) =>
    act(() =>
      root.render(
        <AnimatedWorkspaceTabs onSettled={() => {}}>
          {ids.map((id) => (
            <div role="tab" key={id}>
              {id}
            </div>
          ))}
        </AnimatedWorkspaceTabs>,
      ),
    );
  try {
    await show(["a", "b", "c"]);
    const original = host.children[1];
    await show(["a", "c"]);
    expect(host.children[1]).toBe(original);
    expect(original.hasAttribute("inert")).toBe(true);
    await show(["c"]);
    expect(Array.from(host.children, (el) => el.textContent)).toEqual([
      "a",
      "b",
      "c",
    ]);
    await show(["b", "c"]);
    expect(host.children[1]).toBe(original);
    expect(original.hasAttribute("inert")).toBe(false);
    await act(() => vi.runAllTimersAsync());
    expect(Array.from(host.children, (el) => el.textContent)).toEqual([
      "b",
      "c",
    ]);
  } finally {
    await act(() => root.unmount());
    vi.useRealTimers();
    vi.unstubAllGlobals();
  }
});
