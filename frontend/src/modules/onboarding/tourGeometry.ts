export interface Box {
  top: number;
  left: number;
  width: number;
  height: number;
}

export interface Viewport {
  width: number;
  height: number;
}

/** Space between the spotlit element and its outline. */
const SPOTLIGHT_PAD = 6;
const GAP = 12;
const EDGE = 16;

export function padded(box: Box): Box {
  return {
    top: box.top - SPOTLIGHT_PAD,
    left: box.left - SPOTLIGHT_PAD,
    width: box.width + SPOTLIGHT_PAD * 2,
    height: box.height + SPOTLIGHT_PAD * 2,
  };
}

function clamp(value: number, min: number, max: number) {
  return Math.min(Math.max(value, min), Math.max(min, max));
}

/** Top-left for a card of `card` size beside the spotlight `hole`: right,
 * left, below, then above, whichever fits first; centred when there is no
 * hole or no side fits. Always kept inside the viewport. */
export function placeCard(
  hole: Box | null,
  card: { width: number; height: number },
  view: Viewport,
): { top: number; left: number } {
  const centred = {
    top: clamp((view.height - card.height) / 2, EDGE, view.height - card.height - EDGE),
    left: clamp((view.width - card.width) / 2, EDGE, view.width - card.width - EDGE),
  };
  if (!hole) return centred;
  const alignTop = clamp(hole.top, EDGE, view.height - card.height - EDGE);
  const alignLeft = clamp(hole.left, EDGE, view.width - card.width - EDGE);
  const right = hole.left + hole.width + GAP;
  if (right + card.width + EDGE <= view.width) return { top: alignTop, left: right };
  const left = hole.left - GAP - card.width;
  if (left >= EDGE) return { top: alignTop, left };
  const below = hole.top + hole.height + GAP;
  if (below + card.height + EDGE <= view.height) return { top: below, left: alignLeft };
  const above = hole.top - GAP - card.height;
  if (above >= EDGE) return { top: above, left: alignLeft };
  return centred;
}

/** Bottom right, for a target that takes up the page itself. */
export function cornerCard(
  card: { width: number; height: number },
  view: Viewport,
): { top: number; left: number } {
  return {
    top: Math.max(view.height - card.height - EDGE * 2, EDGE),
    left: Math.max(view.width - card.width - EDGE * 2, EDGE),
  };
}

export function sameBox(a: Box | null, b: Box | null): boolean {
  if (a === b) return true;
  if (!a || !b) return false;
  return (
    a.top === b.top && a.left === b.left && a.width === b.width && a.height === b.height
  );
}

/** Marks the tour's own layers, which the visibility test looks through. */
export const TOUR_LAYER = "data-tour-layer";

/** Whether the element is what a person actually sees at its centre. An
 * element can have a box and still be hidden: clipped by a collapsed pane,
 * or kept mounted in a background workspace tab under the active one. */
function onTop(element: Element, rect: DOMRect): boolean {
  const x = clamp(rect.left + rect.width / 2, 0, window.innerWidth - 1);
  const y = clamp(rect.top + rect.height / 2, 0, window.innerHeight - 1);
  for (const hit of document.elementsFromPoint(x, y)) {
    if (hit.closest(`[${TOUR_LAYER}]`)) continue;
    if (hit.contains(element) && hit !== element) continue;
    return element.contains(hit);
  }
  return false;
}

/** A visible box for the element, or null when a person cannot see it. */
export function boxOf(element: Element | null): Box | null {
  if (!element) return null;
  const rect = element.getBoundingClientRect();
  if (rect.width < 2 || rect.height < 2) return null;
  if (!onTop(element, rect)) return null;
  return { top: rect.top, left: rect.left, width: rect.width, height: rect.height };
}
