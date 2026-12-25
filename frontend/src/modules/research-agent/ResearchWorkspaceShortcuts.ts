import { isEditableShortcutTarget, isPlainUndoShortcut } from "@/lib/keyboardShortcuts";

type WorkspaceUndoShortcutEvent = Pick<
  KeyboardEvent,
  | "altKey"
  | "ctrlKey"
  | "defaultPrevented"
  | "isComposing"
  | "key"
  | "metaKey"
  | "preventDefault"
  | "shiftKey"
  | "target"
>;

export function isWorkspaceUndoShortcut(event: WorkspaceUndoShortcutEvent) {
  return isPlainUndoShortcut(event);
}

export function handleWorkspaceUndoShortcut({
  event,
  activeTabId,
  pickerOpen,
  canGoBack,
  goBack,
}: {
  event: WorkspaceUndoShortcutEvent;
  activeTabId: string | null;
  pickerOpen: boolean;
  canGoBack: (tabId: string) => boolean;
  goBack: (tabId: string) => void;
}) {
  if (!isWorkspaceUndoShortcut(event)) return false;
  if (!activeTabId || pickerOpen || !canGoBack(activeTabId)) return false;
  event.preventDefault();
  goBack(activeTabId);
  return true;
}

export { isEditableShortcutTarget };
