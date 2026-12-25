export interface PopoverBounds {
  left: number;
  top: number;
  right: number;
  bottom: number;
}

const ANCHOR_OFFSET_PX = 12;
const BOUNDS_MARGIN_PX = 8;

export function nodeSummarySizeLimits(bounds: PopoverBounds) {
  return {
    maxWidth: Math.max(1, bounds.right - bounds.left - BOUNDS_MARGIN_PX * 2),
    maxHeight: Math.max(1, bounds.bottom - bounds.top - BOUNDS_MARGIN_PX * 2),
  };
}

export function nodeSummaryPosition(
  anchor: { x: number; y: number },
  size: { width: number; height: number },
  bounds: PopoverBounds,
) {
  const maxRight = bounds.right - BOUNDS_MARGIN_PX;
  const maxBottom = bounds.bottom - BOUNDS_MARGIN_PX;
  let left = anchor.x + ANCHOR_OFFSET_PX;
  let top = anchor.y + ANCHOR_OFFSET_PX;
  if (left + size.width > maxRight) {
    left = anchor.x - ANCHOR_OFFSET_PX - size.width;
  }
  if (top + size.height > maxBottom) {
    top = anchor.y - ANCHOR_OFFSET_PX - size.height;
  }
  // The flip picks the side; the clamp keeps the whole card in the bounds
  // either way, exactly as it does for a card the operator dragged.
  return clampNodeSummaryPosition({ left, top }, size, bounds);
}

/**
 * Where a card the operator dragged may sit: the requested top-left, pulled
 * back so the whole card stays inside the bounds. A card larger than the
 * bounds pins to the top-left margin, where its header (the drag handle and
 * the close button) stays reachable.
 */
export function clampNodeSummaryPosition(
  requested: { left: number; top: number },
  size: { width: number; height: number },
  bounds: PopoverBounds,
) {
  const minLeft = bounds.left + BOUNDS_MARGIN_PX;
  const minTop = bounds.top + BOUNDS_MARGIN_PX;
  const maxLeft = Math.max(minLeft, bounds.right - BOUNDS_MARGIN_PX - size.width);
  const maxTop = Math.max(minTop, bounds.bottom - BOUNDS_MARGIN_PX - size.height);
  return {
    left: Math.min(Math.max(requested.left, minLeft), maxLeft),
    top: Math.min(Math.max(requested.top, minTop), maxTop),
  };
}
