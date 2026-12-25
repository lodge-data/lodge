import { useEffect } from "react";
import { isPlainUndoShortcut, isRedoShortcut } from "@/lib/keyboardShortcuts";

export function useGraphUndoShortcuts({
  active,
  canRedo,
  canUndo,
  onRedo,
  onUndo,
}: {
  active: boolean;
  canRedo: boolean;
  canUndo: boolean;
  onRedo: () => void;
  onUndo: () => void;
}) {
  useEffect(() => {
    if (!active) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (isPlainUndoShortcut(event)) {
        if (!canUndo) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        onUndo();
        return;
      }
      if (isRedoShortcut(event)) {
        if (!canRedo) return;
        event.preventDefault();
        event.stopImmediatePropagation();
        onRedo();
      }
    };
    window.addEventListener("keydown", handleKeyDown, { capture: true });
    return () => {
      window.removeEventListener("keydown", handleKeyDown, { capture: true });
    };
  }, [active, canRedo, canUndo, onRedo, onUndo]);
}
