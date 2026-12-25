import {
  useCallback,
  useEffect,
  useRef,
  useState,
  type KeyboardEvent,
  type PointerEvent,
  type RefObject,
} from "react";

import {
  clampNodeSummaryPosition,
  type PopoverBounds,
} from "./nodeSummaryPosition";

/** Arrow-key step, and the larger one with Shift held. */
const KEY_STEP_PX = 16;
const KEY_STEP_LARGE_PX = 64;
/** Pointer travel before a press on the header becomes a drag, so a plain
 *  click (focusing the handle) never nudges the card. */
const DRAG_THRESHOLD_PX = 3;

/** Controls inside the header keep their own pointer behaviour. */
const INTERACTIVE_SELECTOR =
  "button, a, input, select, textarea, [role='button'], [contenteditable='true']";

/** The move one arrow key makes, or null for any other key. */
export function keyboardDragDelta(
  key: string,
  large: boolean,
): readonly [number, number] | null {
  const step = large ? KEY_STEP_LARGE_PX : KEY_STEP_PX;
  if (key === "ArrowLeft") return [-step, 0];
  if (key === "ArrowRight") return [step, 0];
  if (key === "ArrowUp") return [0, -step];
  if (key === "ArrowDown") return [0, step];
  return null;
}

interface Position {
  left: number;
  top: number;
}

interface DragStart {
  pointerId: number;
  clientX: number;
  clientY: number;
  origin: Position;
  size: { width: number; height: number };
  bounds: PopoverBounds;
  moved: boolean;
  latest: Position;
}

function boundsOf(element: HTMLElement | null | undefined): PopoverBounds {
  const rect = element?.getBoundingClientRect();
  return rect
    ? { left: rect.left, top: rect.top, right: rect.right, bottom: rect.bottom }
    : { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight };
}

/**
 * Drag a summary card by its header, with the pointer or the arrow keys.
 *
 * A pointer drag moves the card directly (one style write per frame, clamped
 * against the bounds read once at pointer-down) and commits the final
 * position to React state on release, so a drag costs no re-renders. The
 * position lives as long as this opening of the card: the owner keys the
 * popover per opening, so closing or reopening elsewhere starts fresh.
 */
export function useNodeSummaryDrag(
  cardRef: RefObject<HTMLElement | null>,
  boundaryElement: HTMLElement | null | undefined,
) {
  const [dragged, setDragged] = useState<Position | null>(null);
  const startRef = useRef<DragStart | null>(null);
  const frameRef = useRef<number | null>(null);

  useEffect(
    () => () => {
      if (frameRef.current !== null) cancelAnimationFrame(frameRef.current);
    },
    [],
  );

  const onPointerDown = useCallback(
    (event: PointerEvent<HTMLElement>) => {
      if (event.button !== 0) return;
      const target = event.target as Element | null;
      if (target?.closest?.(INTERACTIVE_SELECTOR)) return;
      const rect = cardRef.current?.getBoundingClientRect();
      if (!rect) return;
      const origin = { left: rect.left, top: rect.top };
      startRef.current = {
        pointerId: event.pointerId,
        clientX: event.clientX,
        clientY: event.clientY,
        origin,
        size: { width: rect.width, height: rect.height },
        bounds: boundsOf(boundaryElement),
        moved: false,
        latest: origin,
      };
      event.currentTarget.setPointerCapture?.(event.pointerId);
    },
    [boundaryElement, cardRef],
  );

  const onPointerMove = useCallback(
    (event: PointerEvent<HTMLElement>) => {
      const start = startRef.current;
      if (!start || start.pointerId !== event.pointerId) return;
      const dx = event.clientX - start.clientX;
      const dy = event.clientY - start.clientY;
      if (!start.moved && Math.hypot(dx, dy) < DRAG_THRESHOLD_PX) return;
      if (!start.moved) {
        start.moved = true;
        event.currentTarget.dataset.dragging = "true";
      }
      event.preventDefault();
      start.latest = clampNodeSummaryPosition(
        { left: start.origin.left + dx, top: start.origin.top + dy },
        start.size,
        start.bounds,
      );
      if (frameRef.current !== null) return;
      frameRef.current = requestAnimationFrame(() => {
        frameRef.current = null;
        const card = cardRef.current;
        const latest = startRef.current?.latest;
        if (!card || !latest) return;
        card.style.left = `${latest.left}px`;
        card.style.top = `${latest.top}px`;
      });
    },
    [cardRef],
  );

  const endDrag = useCallback((event: PointerEvent<HTMLElement>) => {
    const start = startRef.current;
    if (!start || start.pointerId !== event.pointerId) return;
    startRef.current = null;
    delete event.currentTarget.dataset.dragging;
    if (event.currentTarget.hasPointerCapture?.(event.pointerId)) {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
    if (start.moved) setDragged(start.latest);
  }, []);

  const onKeyDown = useCallback(
    (event: KeyboardEvent<HTMLElement>) => {
      // Keys typed into a header control (the title select while editing)
      // stay with that control.
      if (event.target !== event.currentTarget) return;
      const delta = keyboardDragDelta(event.key, event.shiftKey);
      if (!delta) return;
      const rect = cardRef.current?.getBoundingClientRect();
      if (!rect) return;
      event.preventDefault();
      setDragged({ left: rect.left + delta[0], top: rect.top + delta[1] });
    },
    [cardRef],
  );

  return {
    dragged,
    handleProps: {
      onPointerDown,
      onPointerMove,
      onPointerUp: endDrag,
      onPointerCancel: endDrag,
      onKeyDown,
    },
  };
}
