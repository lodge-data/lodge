import type { WheelEvent as ReactWheelEvent } from "react";

function pixelDeltaY(event: ReactWheelEvent<HTMLElement>): number {
  if (event.deltaMode === WheelEvent.DOM_DELTA_LINE) return event.deltaY * 16;
  if (event.deltaMode === WheelEvent.DOM_DELTA_PAGE) {
    return event.deltaY * window.innerHeight;
  }
  return event.deltaY;
}

function verticalScrollRange(element: HTMLElement): number {
  return Math.max(0, element.scrollHeight - element.clientHeight);
}

function isVerticallyScrollable(element: HTMLElement): boolean {
  const overflowY = window.getComputedStyle(element).overflowY;
  return (
    (overflowY === "auto" || overflowY === "scroll") &&
    verticalScrollRange(element) > 1
  );
}

function hasNestedScrollableTarget(
  target: EventTarget | null,
  container: HTMLElement,
): boolean {
  if (!(target instanceof HTMLElement)) return false;
  let current: HTMLElement | null = target;
  while (current && current !== container) {
    if (isVerticallyScrollable(current)) return true;
    current = current.parentElement;
  }
  return false;
}

function findScrollableAncestor(
  element: HTMLElement | null,
  deltaY: number,
): HTMLElement | null {
  let current = element;
  while (
    current &&
    current !== document.body &&
    current !== document.documentElement
  ) {
    if (isVerticallyScrollable(current)) {
      const maxScrollTop = verticalScrollRange(current);
      if (
        (deltaY > 0 && current.scrollTop < maxScrollTop - 1) ||
        (deltaY < 0 && current.scrollTop > 1)
      ) {
        return current;
      }
    }
    current = current.parentElement;
  }

  const root = document.scrollingElement;
  return root instanceof HTMLElement && isVerticallyScrollable(root)
    ? root
    : null;
}

export function handoffWheelAtBoundary(
  event: ReactWheelEvent<HTMLElement>,
): void {
  if (event.defaultPrevented) return;
  const deltaY = pixelDeltaY(event);
  if (deltaY === 0) return;

  const container = event.currentTarget;
  if (!isVerticallyScrollable(container)) return;
  if (hasNestedScrollableTarget(event.target, container)) return;

  const maxScrollTop = verticalScrollRange(container);
  const atTop = container.scrollTop <= 1;
  const atBottom = container.scrollTop >= maxScrollTop - 1;
  if (!((deltaY < 0 && atTop) || (deltaY > 0 && atBottom))) return;

  const ancestor = findScrollableAncestor(container.parentElement, deltaY);
  if (!ancestor) return;

  const before = ancestor.scrollTop;
  const maxAncestorScrollTop = verticalScrollRange(ancestor);
  ancestor.scrollTop = Math.max(
    0,
    Math.min(maxAncestorScrollTop, ancestor.scrollTop + deltaY),
  );
  if (ancestor.scrollTop !== before) {
    event.stopPropagation();
  }
}
