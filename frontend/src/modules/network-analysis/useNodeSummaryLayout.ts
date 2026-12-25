import { useLayoutEffect, useRef, useState, type RefObject } from "react";

import {
  clampNodeSummaryPosition,
  nodeSummaryPosition,
  nodeSummarySizeLimits,
  type PopoverBounds,
} from "./nodeSummaryPosition";

interface NodeSummaryLayout {
  left: number;
  top: number;
  maxWidth?: number;
  maxHeight?: number;
}

function viewportBounds(): PopoverBounds {
  return { left: 0, top: 0, right: window.innerWidth, bottom: window.innerHeight };
}

/** Keep a portalled summary card wholly inside the pane that owns it.
 * Position and size share one boundary so narrow embeds cannot spill a card
 * across an adjacent decision rail or inspector.
 *
 * ``dragged`` is where the operator moved the card. It replaces the
 * click-point placement and is clamped by the same boundary, so a card
 * dragged to an edge stays whole there as its content grows or the pane
 * resizes. */
export function useNodeSummaryLayout(
  cardRef: RefObject<HTMLDivElement | null>,
  boundaryElement: HTMLElement | null | undefined,
  x: number,
  y: number,
  dragged: { left: number; top: number } | null = null,
): NodeSummaryLayout {
  const [layout, setLayout] = useState<NodeSummaryLayout>({
    left: x + 12,
    top: y + 12,
  });
  // Read by the observers below so a committed drag re-clamps without
  // tearing them down and building them again.
  const draggedRef = useRef(dragged);
  const clampRef = useRef<(() => void) | null>(null);

  useLayoutEffect(() => {
    const card = cardRef.current;
    if (!card) return;
    const clamp = () => {
      const dragged = draggedRef.current;
      const rect = card.getBoundingClientRect();
      const boundary = boundaryElement?.getBoundingClientRect() ?? viewportBounds();
      const position = dragged
        ? clampNodeSummaryPosition(dragged, rect, boundary)
        : nodeSummaryPosition({ x, y }, rect, boundary);
      const limits = nodeSummarySizeLimits(boundary);
      setLayout((current) =>
        current.left === position.left &&
        current.top === position.top &&
        current.maxWidth === limits.maxWidth &&
        current.maxHeight === limits.maxHeight
          ? current
          : { ...position, ...limits },
      );
    };
    clampRef.current = clamp;
    clamp();
    window.addEventListener("resize", clamp);
    const observer =
      typeof ResizeObserver === "undefined" ? null : new ResizeObserver(clamp);
    observer?.observe(card);
    if (boundaryElement) observer?.observe(boundaryElement);
    return () => {
      clampRef.current = null;
      window.removeEventListener("resize", clamp);
      observer?.disconnect();
    };
  }, [boundaryElement, cardRef, x, y]);

  useLayoutEffect(() => {
    draggedRef.current = dragged;
    clampRef.current?.();
  }, [dragged]);

  return layout;
}
