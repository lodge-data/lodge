import { useEffect, useEffectEvent, useRef, useState, type RefObject } from "react";
import type { LibraryItem } from "./api";
import { itemKey } from "./selection";

type SelectionItem = Pick<LibraryItem, "type" | "id">;

export type LayoutRow<T extends SelectionItem = LibraryItem> =
  | { kind: "label"; label: string; height: number }
  | { kind: "items"; first: number; items: T[]; height: number }
  | { kind: "more"; height: number };

export function useLibraryMarquee<T extends SelectionItem>({
  viewport,
  grid,
  columns,
  rows,
  offsets,
  selected,
  setSelected,
}: {
  viewport: RefObject<HTMLDivElement | null>;
  grid: boolean;
  columns: number;
  rows: LayoutRow<T>[];
  offsets: number[];
  selected: Set<string>;
  setSelected: (selection: Set<string>) => void;
}) {
  const [box, setBox] = useState<{
    x: number;
    y: number;
    endX: number;
    endY: number;
  } | null>(null);
  const start = useRef<{ x: number; y: number; selected: Set<string> } | null>(
    null,
  );
  const pointer = useRef<{ x: number; y: number } | null>(null);
  const frame = useRef<number | null>(null);
  const dragged = useRef(false);
  const pointerDown = (event: PointerEvent) => {
    // Menu portals bubble through React while living outside the item surface.
    const surface = event.currentTarget as HTMLDivElement;
    const element = viewport.current;
    if (!element || !surface.contains(event.target as Node)) return;
    const bounds = element.getBoundingClientRect();
    const target = event.target as HTMLElement;
    if (
      !target.closest("[data-library-selection-footer]") &&
      !element.contains(event.target as Node) &&
      (event.clientX > bounds.right ||
        event.clientY > bounds.bottom ||
        (event.clientX >= bounds.left && event.clientY >= bounds.top))
    )
      return;
    if (
      event.button !== 0 ||
      event.pointerType === "touch" ||
      (event.target as HTMLElement).closest(
        "button, a, input, select, textarea, [data-library-drag-handle]",
      ) ||
      (grid && (event.target as HTMLElement).closest("[data-library-item]"))
    )
      return;
    element.focus({ preventScroll: true });
    event.preventDefault();
    dragged.current = false;
    const x = event.clientX - bounds.left,
      y = Math.min(event.clientY, bounds.bottom) - bounds.top + element.scrollTop;
    start.current = {
      x,
      y,
      selected:
        event.metaKey || event.ctrlKey || event.shiftKey
          ? new Set(selected)
          : new Set(),
    };
    if (
      !(event.target as HTMLElement).closest("[data-library-item]") &&
      !event.metaKey &&
      !event.ctrlKey &&
      !event.shiftKey
    )
      setSelected(new Set());
  };
  const updateBox = () => {
    const element = viewport.current;
    if (!start.current || !pointer.current || !element) return;
    const bounds = element.getBoundingClientRect();
    const endX = pointer.current.x - bounds.left,
      endY = pointer.current.y - bounds.top + element.scrollTop;
    const { x, y } = start.current;
    if (Math.abs(endX - x) + Math.abs(endY - y) < 4) return;
    dragged.current = true;
    setBox({
      x: bounds.left + x,
      y: bounds.top + y - element.scrollTop,
      endX: pointer.current.x,
      endY: pointer.current.y,
    });
    const next = new Set(start.current.selected);
    const inset = grid ? 12 : 0;
    const cellWidth = (bounds.width - inset * 2) / columns;
    const top = Math.min(y, endY),
      bottom = Math.max(y, endY),
      left = Math.min(x, endX),
      right = Math.max(x, endX);
    rows.forEach((entry, index) => {
      if (entry.kind !== "items") return;
      const rowTop = offsets[index];
      if (rowTop > bottom || rowTop + entry.height < top) return;
      entry.items.forEach((item, column) => {
        const cellLeft = inset + column * cellWidth;
        if (cellLeft <= right && cellLeft + cellWidth >= left)
          next.add(itemKey(item));
      });
    });
    setSelected(next);
  };
  const autoScroll = () => {
    frame.current = null;
    const element = viewport.current;
    if (!element || !pointer.current || !start.current) return;
    const bounds = element.getBoundingClientRect();
    const delta =
      pointer.current.y < bounds.top + 28
        ? -16
        : pointer.current.y > bounds.bottom - 28
          ? 16
          : 0;
    const previousTop = element.scrollTop;
    if (delta) element.scrollTop += delta;
    updateBox();
    if (delta && previousTop !== element.scrollTop)
      frame.current = requestAnimationFrame(autoScroll);
  };
  const stopMarquee = () => {
    start.current = null;
    pointer.current = null;
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = null;
    setBox(null);
  };
  const resumeScroll = useEffectEvent(() => {
    if (!dragged.current || !start.current || !pointer.current) return;
    if (frame.current !== null) cancelAnimationFrame(frame.current);
    frame.current = requestAnimationFrame(autoScroll);
  });
  // Continue a held edge drag when a newly loaded page extends the list.
  useEffect(() => { resumeScroll(); }, [rows, offsets]);
  useEffect(
    () => () => {
      if (frame.current !== null) cancelAnimationFrame(frame.current);
    },
    [],
  );
  useEffect(() => {
    const surface =
      viewport.current?.closest<HTMLDivElement>(
        "[data-library-selection-surface]",
      ) ?? viewport.current;
    if (!surface) return;
    const move = (event: PointerEvent) => {
      if (!start.current) return;
      pointer.current = { x: event.clientX, y: event.clientY };
      updateBox();
      if (dragged.current && !surface.hasPointerCapture(event.pointerId))
        surface.setPointerCapture(event.pointerId);
      if (frame.current === null)
        frame.current = requestAnimationFrame(autoScroll);
    };
    const up = () => {
      updateBox();
      stopMarquee();
    };
    const cancel = () => {
      dragged.current = false;
      stopMarquee();
    };
    const drag = (event: DragEvent) => {
      if (start.current) event.preventDefault();
    };
    const click = (event: MouseEvent) => {
      if (!dragged.current) return;
      dragged.current = false;
      event.preventDefault();
      event.stopPropagation();
    };
    surface.addEventListener("pointerdown", pointerDown);
    surface.addEventListener("pointermove", move);
    surface.addEventListener("pointerup", up);
    surface.addEventListener("pointercancel", cancel);
    surface.addEventListener("lostpointercapture", stopMarquee);
    surface.addEventListener("dragstart", drag, true);
    surface.addEventListener("click", click, true);
    return () => {
      surface.removeEventListener("pointerdown", pointerDown);
      surface.removeEventListener("pointermove", move);
      surface.removeEventListener("pointerup", up);
      surface.removeEventListener("pointercancel", cancel);
      surface.removeEventListener("lostpointercapture", stopMarquee);
      surface.removeEventListener("dragstart", drag, true);
      surface.removeEventListener("click", click, true);
    };
  });
  return { box };
}
