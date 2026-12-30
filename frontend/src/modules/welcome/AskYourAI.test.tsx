// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";

const { copyText } = vi.hoisted(() => ({ copyText: vi.fn(async () => true) }));
vi.mock("./copyText", () => ({ copyText }));
const { AskYourAI } = await import("./AskYourAI");

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

it("opens the person's AI with the question written, then says what to do with the answer", async () => {
  const container = document.createElement("div");
  document.body.append(container);
  const root = createRoot(container);
  await act(async () => root.render(<AskYourAI />));

  const links = [...container.querySelectorAll("a")];
  expect(links.map((link) => new URL(link.href).host)).toEqual(["chatgpt.com", "claude.ai"]);
  const question = new URL(links[0].href).searchParams.get("q");
  expect(question).toContain("From what you know about me and my work");

  links[0].addEventListener("click", (event) => event.preventDefault());
  await act(async () => links[0].click());
  expect(copyText).toHaveBeenCalledWith(question);
  expect(container.textContent).toContain("paste it in the box above");
  await act(async () => root.unmount());
});
