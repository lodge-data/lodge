import type { SpreadsheetPresenceCanvasFrame } from "./presenceOverlay";

export function isReadOnlySpreadsheetEditKey(event: KeyboardEvent): boolean {
  const key = event.key;
  if (event.metaKey || event.ctrlKey) {
    return !["a", "c", "A", "C"].includes(key);
  }
  if (event.altKey) return false;
  if (["Backspace", "Delete", "Enter", "F2", "Paste", "Cut"].includes(key)) {
    return true;
  }
  return key.length === 1;
}

export function isStructuralSheetCommand(id: unknown): boolean {
  if (typeof id !== "string") return false;
  return [
    "insert-sheet",
    "remove-sheet",
    "worksheet-name",
    "worksheet-order",
    "worksheet-row-count",
    "worksheet-column-count",
    "insert-row",
    "remove-row",
    "insert-col",
    "remove-col",
    "move-row",
    "move-col",
    "move-range",
    "delete-range",
    "insert-range",
    "clear-selection-content",
    "clear-selection-all",
  ].some((token) => id.includes(token));
}

export function isSpreadsheetGeometryCommand(id: unknown): boolean {
  if (typeof id !== "string") return false;
  const normalized = id.toLowerCase();
  return [
    "scroll",
    "zoom",
    "row-count",
    "column-count",
    "row-height",
    "column-width",
    "col-width",
    "resize",
    "freeze",
    "hide",
    "unhide",
    "insert-row",
    "remove-row",
    "insert-col",
    "remove-col",
  ].some((token) => normalized.includes(token));
}

export function eventHitsSpreadsheetCanvas(
  event: PointerEvent,
  container: HTMLDivElement | null,
): boolean {
  if (!container) return false;
  const canvas = findSpreadsheetCanvas(container);
  if (!canvas) return false;
  const rect = canvas.getBoundingClientRect();
  return (
    event.clientX >= rect.left &&
    event.clientX <= rect.right &&
    event.clientY >= rect.top &&
    event.clientY <= rect.bottom
  );
}

export function isEditableEventTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  return (
    target.isContentEditable ||
    target.tagName === "INPUT" ||
    target.tagName === "TEXTAREA" ||
    target.tagName === "SELECT"
  );
}

export function readSpreadsheetCanvasFrame(
  container: HTMLDivElement | null,
): SpreadsheetPresenceCanvasFrame | null {
  if (!container) return null;
  const containerRect = container.getBoundingClientRect();
  const canvas = findSpreadsheetCanvas(container);
  if (!canvas) return null;
  const rect = canvas.getBoundingClientRect();
  return {
    left: rect.left - containerRect.left,
    top: rect.top - containerRect.top,
    width: rect.width,
    height: rect.height,
  };
}

function findSpreadsheetCanvas(
  container: HTMLDivElement,
): HTMLCanvasElement | null {
  return (
    Array.from(container.querySelectorAll("canvas"))
      .filter(
        (candidate) => candidate.clientWidth > 0 && candidate.clientHeight > 0,
      )
      .sort(
        (left, right) =>
          right.clientWidth * right.clientHeight -
          left.clientWidth * left.clientHeight,
      )[0] ?? null
  );
}
