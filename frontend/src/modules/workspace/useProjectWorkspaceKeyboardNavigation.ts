import { useEffect } from "react";
import type { Dispatch, SetStateAction } from "react";
import type { AssetDescriptor } from "@/modules/workspace/api";
import { selectionKey } from "@/modules/workspace/format";
import { NON_TEXT_INPUT_TYPES } from "@/modules/workspace/projectWorkspaceState";
import type { WorkspaceViewMode } from "@/modules/workspace/ViewModeToggle";

export function useProjectWorkspaceKeyboardNavigation({
  ready,
  displayOrder,
  focusedIndex,
  activeAssetKey,
  selectionSize,
  onOpenAsset,
  onToggleSelect,
  onSelectAllVisible,
  onClearSelection,
  setFocusedIndex,
  setActiveAssetKey,
  setSelection,
  setSelectionAnchor,
  setViewMode,
}: {
  ready: boolean;
  displayOrder: AssetDescriptor[];
  focusedIndex: number | null;
  activeAssetKey: string | null;
  selectionSize: number;
  onOpenAsset: (asset: AssetDescriptor) => void;
  onToggleSelect: (asset: AssetDescriptor) => void;
  onSelectAllVisible: () => void;
  onClearSelection: () => void;
  setFocusedIndex: Dispatch<SetStateAction<number | null>>;
  setActiveAssetKey: Dispatch<SetStateAction<string | null>>;
  setSelection: Dispatch<SetStateAction<Set<string>>>;
  setSelectionAnchor: (key: string) => void;
  setViewMode: (next: WorkspaceViewMode) => void;
}) {
  useEffect(() => {
    function handler(e: KeyboardEvent) {
      const target = e.target as HTMLElement | null;
      const editable =
        target &&
        ((target.tagName === "INPUT" &&
          !NON_TEXT_INPUT_TYPES.has(
            (target as HTMLInputElement).type.toLowerCase(),
          )) ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable);
      if (editable) return;
      if (!ready || displayOrder.length === 0) return;
      const max = displayOrder.length - 1;
      const isPlainOrShift = !e.metaKey && !e.ctrlKey && !e.altKey;
      const isDown =
        isPlainOrShift &&
        (e.key === "j" || e.key === "J" || e.key === "ArrowDown");
      const isUp =
        isPlainOrShift &&
        (e.key === "k" || e.key === "K" || e.key === "ArrowUp");

      if (isDown || isUp) {
        e.preventDefault();
        const current = focusedIndex;
        const next = isDown
          ? current == null
            ? 0
            : Math.min(max, current + 1)
          : current == null
            ? 0
            : Math.max(0, current - 1);
        setFocusedIndex(next);
        if (e.shiftKey) {
          const asset = displayOrder[next];
          if (asset) {
            const key = selectionKey(asset);
            setSelection((prev) => {
              if (prev.has(key)) return prev;
              const out = new Set(prev);
              out.add(key);
              return out;
            });
            setSelectionAnchor(key);
          }
        }
        return;
      }
      if (e.key === "Enter") {
        if (focusedIndex == null) return;
        const asset = displayOrder[focusedIndex];
        if (asset) {
          e.preventDefault();
          onOpenAsset(asset);
        }
        return;
      }
      if (e.key === " " || e.key === "x") {
        const onBody = !target || target === document.body;
        if (!onBody || focusedIndex == null) return;
        const asset = displayOrder[focusedIndex];
        if (asset) {
          e.preventDefault();
          onToggleSelect(asset);
        }
        return;
      }
      if ((e.metaKey || e.ctrlKey) && e.key.toLowerCase() === "a") {
        e.preventDefault();
        onSelectAllVisible();
        return;
      }
      if (e.key === "Escape") {
        if (selectionSize > 0) {
          e.preventDefault();
          onClearSelection();
        } else if (activeAssetKey) {
          e.preventDefault();
          setActiveAssetKey(null);
        } else if (focusedIndex != null) {
          e.preventDefault();
          setFocusedIndex(null);
        }
        return;
      }
      if (e.key === "g") {
        e.preventDefault();
        setViewMode("grid");
        return;
      }
      if (e.key === "l") {
        e.preventDefault();
        setViewMode("list");
      }
    }
    window.addEventListener("keydown", handler);
    return () => window.removeEventListener("keydown", handler);
  }, [
    ready,
    displayOrder,
    focusedIndex,
    activeAssetKey,
    selectionSize,
    onOpenAsset,
    onToggleSelect,
    onSelectAllVisible,
    onClearSelection,
    setFocusedIndex,
    setActiveAssetKey,
    setSelection,
    setSelectionAnchor,
    setViewMode,
  ]);
}
