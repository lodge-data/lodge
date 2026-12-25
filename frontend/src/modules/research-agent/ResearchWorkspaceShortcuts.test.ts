import { describe, expect, it, vi } from "vitest";

import {
  handleWorkspaceUndoShortcut,
  isEditableShortcutTarget,
  isWorkspaceUndoShortcut,
} from "./ResearchWorkspaceShortcuts";

function shortcutEvent(overrides: Partial<KeyboardEvent> = {}) {
  return {
    altKey: false,
    ctrlKey: false,
    defaultPrevented: false,
    isComposing: false,
    key: "z",
    metaKey: true,
    preventDefault: vi.fn(),
    shiftKey: false,
    target: null,
    ...overrides,
  } as unknown as KeyboardEvent;
}

describe("workspace undo shortcut", () => {
  it("recognizes plain Cmd/Ctrl+Z outside editable targets", () => {
    expect(isWorkspaceUndoShortcut(shortcutEvent({ metaKey: true }))).toBe(true);
    expect(
      isWorkspaceUndoShortcut(shortcutEvent({ ctrlKey: true, metaKey: false })),
    ).toBe(true);
  });

  it("does not steal text/editor undo", () => {
    expect(
      isWorkspaceUndoShortcut(
        shortcutEvent({ target: { tagName: "input" } as unknown as EventTarget }),
      ),
    ).toBe(false);
    expect(
      isWorkspaceUndoShortcut(
        shortcutEvent({
          target: { isContentEditable: true } as unknown as EventTarget,
        }),
      ),
    ).toBe(false);
    expect(
      isWorkspaceUndoShortcut(
        shortcutEvent({
          target: {
            getAttribute: (name: string) => (name === "role" ? "textbox" : null),
          } as unknown as EventTarget,
        }),
      ),
    ).toBe(false);
  });

  it("ignores redo and already-handled key events", () => {
    expect(isWorkspaceUndoShortcut(shortcutEvent({ shiftKey: true }))).toBe(false);
    expect(isWorkspaceUndoShortcut(shortcutEvent({ defaultPrevented: true }))).toBe(
      false,
    );
    expect(isWorkspaceUndoShortcut(shortcutEvent({ isComposing: true }))).toBe(
      false,
    );
  });

  it("detects editable ancestors", () => {
    expect(
      isEditableShortcutTarget({
        closest: (selector: string) =>
          selector.includes("contenteditable") ? {} : null,
      } as unknown as EventTarget),
    ).toBe(true);
  });

  it("steps active workspace history only when back history exists", () => {
    const event = shortcutEvent();
    const goBack = vi.fn();

    expect(
      handleWorkspaceUndoShortcut({
        event,
        activeTabId: "tab-1",
        pickerOpen: false,
        canGoBack: () => true,
        goBack,
      }),
    ).toBe(true);

    expect(event.preventDefault).toHaveBeenCalledTimes(1);
    expect(goBack).toHaveBeenCalledWith("tab-1");
  });

  it("leaves Cmd/Ctrl+Z alone when no active workspace can go back", () => {
    const event = shortcutEvent();
    const goBack = vi.fn();

    expect(
      handleWorkspaceUndoShortcut({
        event,
        activeTabId: "tab-1",
        pickerOpen: false,
        canGoBack: () => false,
        goBack,
      }),
    ).toBe(false);

    expect(event.preventDefault).not.toHaveBeenCalled();
    expect(goBack).not.toHaveBeenCalled();
  });

  it("does not target the hidden active tab while the picker is open", () => {
    const event = shortcutEvent();
    const goBack = vi.fn();

    expect(
      handleWorkspaceUndoShortcut({
        event,
        activeTabId: "tab-1",
        pickerOpen: true,
        canGoBack: () => true,
        goBack,
      }),
    ).toBe(false);

    expect(event.preventDefault).not.toHaveBeenCalled();
    expect(goBack).not.toHaveBeenCalled();
  });
});
