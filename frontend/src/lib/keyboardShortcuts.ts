type ShortcutEvent = Pick<
  KeyboardEvent,
  | "altKey"
  | "ctrlKey"
  | "defaultPrevented"
  | "isComposing"
  | "key"
  | "metaKey"
  | "shiftKey"
  | "target"
>;

type EditableTarget = EventTarget & {
  closest?: (selector: string) => unknown;
  getAttribute?: (name: string) => string | null;
  isContentEditable?: boolean;
  parentElement?: EditableTarget | null;
  tagName?: string;
};

const EDITABLE_SHORTCUT_SELECTOR =
  'input, textarea, select, [contenteditable="true"], [role="textbox"], [role="searchbox"]';

export function isPlainUndoShortcut(event: ShortcutEvent) {
  return isModifiedZ(event) && !event.shiftKey;
}

export function isRedoShortcut(event: ShortcutEvent) {
  return isModifiedZ(event) && event.shiftKey;
}

export function isEditableShortcutTarget(target: EventTarget | null): boolean {
  const element = getElementLikeTarget(target);
  if (!element) return false;

  const tagName = element.tagName?.toLowerCase();
  if (tagName === "input" || tagName === "textarea" || tagName === "select") {
    return true;
  }
  if (element.isContentEditable === true) return true;
  const role = element.getAttribute?.("role");
  if (role === "textbox" || role === "searchbox") return true;
  return Boolean(element.closest?.(EDITABLE_SHORTCUT_SELECTOR));
}

function isModifiedZ(event: ShortcutEvent) {
  if (event.defaultPrevented || event.isComposing) return false;
  if (event.altKey) return false;
  if (!event.metaKey && !event.ctrlKey) return false;
  if (event.key.toLowerCase() !== "z") return false;
  return !isEditableShortcutTarget(event.target);
}

function getElementLikeTarget(target: EventTarget | null): EditableTarget | null {
  if (!target || typeof target !== "object") return null;
  const candidate = target as EditableTarget;
  if (
    typeof candidate.tagName === "string" ||
    typeof candidate.closest === "function" ||
    typeof candidate.getAttribute === "function" ||
    candidate.isContentEditable === true
  ) {
    return candidate;
  }
  return candidate.parentElement ?? null;
}
