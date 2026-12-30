// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { ConnectStep } from "./ConnectStep";
import { AI_NAMES, type WelcomeAI } from "./model";
import { useConnectParts } from "./useConnectParts";

let container: HTMLDivElement;
let root: ReturnType<typeof createRoot>;
const onInside = vi.fn();

function Step({ ai, part }: { ai: WelcomeAI; part: number }) {
  return (
    <ConnectStep
      ai={ai}
      part={part}
      parts={useConnectParts(ai)}
      aiName={AI_NAMES[ai]}
      onPart={vi.fn()}
      onOther={vi.fn()}
      onInside={onInside}
    />
  );
}

const show = (ai: WelcomeAI, part: number) =>
  act(async () => root.render(<Step ai={ai} part={part} />));

beforeEach(() => {
  Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
  onInside.mockClear();
  container = document.createElement("div");
  root = createRoot(container);
});
afterEach(() => act(async () => root.unmount()));

it("says which accounts can add Lodge before the first step", async () => {
  await show("gemini", 0);
  expect(container.textContent).toContain("Work and school accounts do not have it yet");
  await show("chatgpt", 0);
  expect(container.textContent).toContain("ChatGPT Business, Enterprise and Edu");
});

it.each([0, 1, 2])("offers the AI inside Lodge on part %i", async (part) => {
  await show("gemini", part);
  const button = [...container.querySelectorAll("button")].find(
    (item) => item.textContent === "Use the AI inside Lodge",
  );
  await act(async () => button?.click());
  expect(onInside).toHaveBeenCalledOnce();
});
