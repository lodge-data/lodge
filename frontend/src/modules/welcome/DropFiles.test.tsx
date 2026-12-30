// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, expect, it, vi } from "vitest";

import { DropFiles } from "./DropFiles";

vi.stubGlobal("IS_REACT_ACT_ENVIRONMENT", true);

const file = new File(["a"], "orders.csv");
let root: Root;
const onFiles = vi.fn();

function drag(type: string, types = ["Files"]) {
  const event = new Event(type, { bubbles: true, cancelable: true });
  Object.assign(event, { dataTransfer: { types, files: [file] } });
  act(() => void window.dispatchEvent(event));
  return event;
}
const shown = () => document.querySelector(".lw-drop") !== null;

beforeEach(() => {
  onFiles.mockReset();
  root = createRoot(document.body.appendChild(document.createElement("div")));
  act(() => root.render(<DropFiles onFiles={onFiles} />));
});
afterEach(() => act(() => root.unmount()));

it("takes a file dropped anywhere and keeps the browser from opening it", () => {
  drag("dragenter");
  expect(shown()).toBe(true);
  expect(drag("drop").defaultPrevented).toBe(true);
  expect(onFiles).toHaveBeenCalledWith([file]);
  expect(shown()).toBe(false);
});

it("stays up while moving across the page and goes when the file leaves", () => {
  drag("dragenter");
  drag("dragenter");
  drag("dragleave");
  expect(shown()).toBe(true);
  drag("dragleave");
  expect(shown()).toBe(false);
});

it("ignores dragged text", () => {
  drag("dragenter", ["text/plain"]);
  expect(shown()).toBe(false);
  expect(drag("drop", ["text/plain"]).defaultPrevented).toBe(false);
  expect(onFiles).not.toHaveBeenCalled();
});
