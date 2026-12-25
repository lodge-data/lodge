// Kept apart from ShellSplitLayout so that file exports only components
// (Fast Refresh), and so the placement math is testable on its own.

export interface ShellTooltipPosition {
  top?: number;
  bottom?: number;
  left?: number;
  right?: number;
  maxWidth: number;
  transform?: string;
}

const TOOLTIP_OFFSET = 4;
const TOOLTIP_VIEWPORT_PADDING = 8;
// Gap between a rail icon and the tooltip beside it.
const TOOLTIP_SIDE_GAP = 8;
// Room a one- or two-line tooltip needs below its trigger before it flips above.
const TOOLTIP_ROOM_BELOW = 48;

/** Where the tooltip goes for a trigger at ``rect`` in a viewport of this size. */
export function shellTooltipPosition(
  rect: Pick<DOMRect, "top" | "bottom" | "left" | "right" | "height">,
  side: "below" | "right",
  viewport: { width: number; height: number },
): ShellTooltipPosition {
  if (side === "right") {
    const left = rect.right + TOOLTIP_SIDE_GAP;
    return {
      top: rect.top + rect.height / 2,
      left,
      transform: "translateY(-50%)",
      maxWidth: Math.max(0, viewport.width - left - TOOLTIP_VIEWPORT_PADDING),
    };
  }
  const anchorLeft = rect.right <= viewport.width / 2;
  const edge = anchorLeft
    ? Math.max(TOOLTIP_VIEWPORT_PADDING, rect.left)
    : Math.max(TOOLTIP_VIEWPORT_PADDING, viewport.width - rect.right);
  const vertical =
    rect.bottom + TOOLTIP_OFFSET + TOOLTIP_ROOM_BELOW > viewport.height
      ? { bottom: viewport.height - rect.top + TOOLTIP_OFFSET }
      : { top: rect.bottom + TOOLTIP_OFFSET };
  return {
    ...vertical,
    ...(anchorLeft ? { left: edge } : { right: edge }),
    maxWidth: Math.max(0, viewport.width - edge - TOOLTIP_VIEWPORT_PADDING),
  };
}
