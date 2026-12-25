import { describe, expect, it } from "vitest";

import {
  isEditableShortcutTarget,
  isPlainUndoShortcut,
  isRedoShortcut,
} from "./keyboardShortcuts";

function shortcutEvent(overrides: Partial<KeyboardEvent> = {}) {
  return {
    altKey: false,
    ctrlKey: false,
    defaultPrevented: false,
    isComposing: false,
    key: "z",
    metaKey: true,
    shiftKey: false,
    target: null,
    ...overrides,
  } as KeyboardEvent;
}

describe("keyboard shortcut guards", () => {
  it("recognizes Cmd/Ctrl+Z and Cmd/Ctrl+Shift+Z outside editors", () => {
    expect(isPlainUndoShortcut(shortcutEvent())).toBe(true);
    expect(isRedoShortcut(shortcutEvent({ shiftKey: true }))).toBe(true);
    expect(isPlainUndoShortcut(shortcutEvent({ shiftKey: true }))).toBe(false);
    expect(
      isPlainUndoShortcut(shortcutEvent({ ctrlKey: true, metaKey: false })),
    ).toBe(true);
  });

  it("does not steal editable-target undo", () => {
    expect(
      isPlainUndoShortcut(
        shortcutEvent({ target: { tagName: "textarea" } as unknown as EventTarget }),
      ),
    ).toBe(false);
    expect(
      isPlainUndoShortcut(
        shortcutEvent({
          target: {
            getAttribute: (name: string) => (name === "role" ? "textbox" : null),
          } as unknown as EventTarget,
        }),
      ),
    ).toBe(false);
    expect(
      isEditableShortcutTarget({ isContentEditable: true } as unknown as EventTarget),
    ).toBe(true);
  });

  it("ignores composing and already-handled events", () => {
    expect(isPlainUndoShortcut(shortcutEvent({ defaultPrevented: true }))).toBe(
      false,
    );
    expect(isPlainUndoShortcut(shortcutEvent({ isComposing: true }))).toBe(false);
  });
});
