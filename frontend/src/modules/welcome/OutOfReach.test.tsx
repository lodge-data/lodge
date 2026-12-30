// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";

import { OutOfReach } from "./OutOfReach";

it("names the address and offers AIs that work from this computer", async () => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  const container = document.createElement("div");
  const root = createRoot(container);
  const onPick = vi.fn();
  await act(async () => root.render(<OutOfReach aiName="Claude" onPick={onPick} />));

  expect(container.textContent).toContain(window.location.origin);
  const buttons = [...container.querySelectorAll("button")];
  expect(buttons.map((button) => button.textContent)).toEqual([
    "Claude Code",
    "Codex",
    "Cursor",
    "AI inside Lodge",
  ]);
  await act(async () => buttons[0].click());
  expect(onPick).toHaveBeenCalledWith("claude_code");
  await act(async () => root.unmount());
});
