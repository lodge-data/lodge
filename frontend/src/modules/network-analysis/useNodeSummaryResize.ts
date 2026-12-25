import { useRef, useState, type PointerEvent, type KeyboardEvent, type RefObject } from "react";
import { keyboardDragDelta } from "./useNodeSummaryDrag";

interface Size { width: number; height: number }
interface Start extends Size {
  pointerId: number;
  x: number;
  y: number;
  maxWidth: number;
  maxHeight: number;
}

export function boundedSummarySize(size: Size, max: Size): Size {
  return {
    width: Math.min(Math.max(size.width, 240), max.width),
    height: Math.min(Math.max(size.height, 160), max.height),
  };
}

/** Resize the card with a pointer or arrow keys, within its owning pane. */
export function useNodeSummaryResize(
  cardRef: RefObject<HTMLElement | null>,
  boundary: HTMLElement | null | undefined,
) {
  const [size, setSize] = useState<Size>();
  const [anchor, setAnchor] = useState<{left: number; top: number} | null>(null);
  const start = useRef<Start | null>(null);
  const measure = () => {
    const rect = cardRef.current?.getBoundingClientRect();
    if (!rect) return null;
    const bounds = boundary?.getBoundingClientRect();
    return { rect, max: {
      width: Math.max(1, (bounds?.right ?? window.innerWidth) - rect.left - 8),
      height: Math.max(1, (bounds?.bottom ?? window.innerHeight) - rect.top - 8),
    } };
  };
  const finish = (event: PointerEvent<HTMLButtonElement>) => {
    if (start.current?.pointerId !== event.pointerId) return;
    start.current = null;
    if (event.currentTarget.hasPointerCapture(event.pointerId)) event.currentTarget.releasePointerCapture(event.pointerId);
  };
  return {
    size, anchor,
    handleProps: {
      onPointerDown(event: PointerEvent<HTMLButtonElement>) {
        if (event.button !== 0) return;
        const measured = measure();
        if (!measured) return;
        event.preventDefault();
        event.currentTarget.focus();
        const { rect, max } = measured;
        setAnchor({left: rect.left, top: rect.top});
        start.current = { width: rect.width, height: rect.height, pointerId: event.pointerId,
          x: event.clientX, y: event.clientY, maxWidth: max.width, maxHeight: max.height };
        event.currentTarget.setPointerCapture(event.pointerId);
      },
      onPointerMove(event: PointerEvent<HTMLButtonElement>) {
        const initial = start.current;
        if (!initial || initial.pointerId !== event.pointerId) return;
        setSize(boundedSummarySize({ width: initial.width + event.clientX - initial.x,
          height: initial.height + event.clientY - initial.y },
        { width: initial.maxWidth, height: initial.maxHeight }));
      },
      onPointerUp: finish,
      onPointerCancel: finish,
      onLostPointerCapture() { start.current = null; },
      onKeyDown(event: KeyboardEvent<HTMLButtonElement>) {
        const delta = keyboardDragDelta(event.key, event.shiftKey);
        const measured = measure();
        if (!delta || !measured) return;
        event.preventDefault();
        const {rect, max} = measured;
        setAnchor({left: rect.left, top: rect.top});
        setSize(boundedSummarySize({width: rect.width + delta[0], height: rect.height + delta[1]}, max));
      },
    },
  };
}

