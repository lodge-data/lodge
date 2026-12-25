// @vitest-environment jsdom
import { act, StrictMode, useState } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useEditorSession } from "./useEditorSession";

(globalThis as typeof globalThis & { IS_REACT_ACT_ENVIRONMENT: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const host = document.createElement("div");
const root = createRoot(host);
let edit: (value: string) => void;
const cleanup = vi.fn();
const initialize = vi.fn();
function Editor({ open, id, defaults }: { open: boolean; id: string; defaults: { name: string } }) {
  const [name, setName] = useState("");
  edit = setName;
  useEditorSession(open, id, () => {
    initialize(id);
    setName(defaults.name);
    return cleanup;
  });
  return <input value={name} readOnly />;
}
function render(open: boolean, id: string, name: string) {
  act(() => root.render(<StrictMode><Editor open={open} id={id} defaults={{ name }} /></StrictMode>));
}
function value() { return host.querySelector("input")?.value; }

afterEach(() => { act(() => root.render(null)); vi.clearAllMocks(); });

describe("editor sessions", () => {
  it("preserves edits through recreated defaults and parent refreshes", () => {
    render(true, "one", "Original");
    act(() => edit("Unfinished edit"));
    const calls = initialize.mock.calls.length;
    for (let i = 0; i < 10; i++) render(true, "one", `Refresh ${i}`);
    expect(value()).toBe("Unfinished edit");
    expect(initialize).toHaveBeenCalledTimes(calls);
  });

  it("uses the latest defaults on reopen and when switching identity", () => {
    render(true, "one", "Original");
    act(() => edit("Unsaved"));
    render(false, "one", "Latest");
    render(true, "one", "Latest");
    expect(value()).toBe("Latest");
    act(() => edit("Unsaved"));
    render(true, "two", "Other item");
    expect(value()).toBe("Other item");
  });

  it("cleans up pending work on close, identity change, and unmount", () => {
    render(true, "one", "Original");
    cleanup.mockClear();
    render(true, "two", "Other");
    expect(cleanup).toHaveBeenCalledTimes(1);
    render(false, "two", "Other");
    expect(cleanup).toHaveBeenCalledTimes(2);
    render(true, "two", "Other");
    act(() => root.render(null));
    expect(cleanup).toHaveBeenCalledTimes(3);
  });
});
